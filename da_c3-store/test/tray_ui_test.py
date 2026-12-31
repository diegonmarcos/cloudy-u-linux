#!/usr/bin/env python3
"""#2150: the desktop app's tray, headless. Runs the built c3-store-app against a fixture c3 API and reads what it
publishes on D-Bus, as a desktop shell would: StatusNotifierItem (icon, badge), dbusmenu (state, menu, clicks) and
org.freedesktop.Notifications (notices).

Run inside `dbus-run-session` + `xvfb-run`:  tray_ui_test.py <c3-store-app binary> <screenshot dir>
"""
import json, os, subprocess, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import dbus, dbus.service
from dbus.mainloop.glib import DBusGMainLoop
from gi.repository import GLib
from PIL import Image

APP, SHOTS = os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2])
ICONS = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'app', 'src-tauri', 'icons')

def item(i, state, latest='sha256:a', ready=False):
    return {'id': i, 'name': i, 'state': state, 'latest': latest, 'running': 'sha256:a', 'install_ready': ready,
            'download': {'state': 'none'}, 'fetch': {'state': 'error' if state == 'error' else 'ok', 'detail': 'denied by registry'}}

HOSTS = {'alpha': [item('web', 'current'), item('db', 'error')], 'beta': [item('proxy', 'ready', ready=True), item('mail', 'current')]}
CALLS = []

class Api(BaseHTTPRequestHandler):
    def reply(self, v):
        b = json.dumps(v).encode()
        self.send_response(200)
        self.send_header('Content-Length', str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if self.path == '/stores':
            return self.reply({'hosts': [{'host': h, 'reporting': True} for h in HOSTS]})
        h = self.path.split('/')[2]
        self.reply({'host': h, 'stale': False, 'items': HOSTS[h]})

    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        CALLS.append((req['params']['name'], req['params']['arguments'].get('host')))
        self.reply({'jsonrpc': '2.0', 'id': 1, 'result': {'content': [{'type': 'text', 'text': '{"ok":true}'}]}})

    def log_message(self, *a):
        pass

DBusGMainLoop(set_as_default=True)
BUS = dbus.SessionBus()
ITEMS, NOTICES = [], []

class Watcher(dbus.service.Object):
    IFACE = 'org.kde.StatusNotifierWatcher'

    @dbus.service.method(IFACE, in_signature='s', sender_keyword='sender')
    def RegisterStatusNotifierItem(self, service, sender=None):
        ITEMS.append((sender, service) if service.startswith('/') else (service, '/StatusNotifierItem'))

    @dbus.service.method(IFACE, in_signature='s')
    def RegisterStatusNotifierHost(self, service):
        pass

    @dbus.service.method(dbus.PROPERTIES_IFACE, in_signature='ss', out_signature='v')
    def Get(self, iface, prop):
        return self.GetAll(iface)[prop]

    @dbus.service.method(dbus.PROPERTIES_IFACE, in_signature='s', out_signature='a{sv}')
    def GetAll(self, iface):
        return {'IsStatusNotifierHostRegistered': dbus.Boolean(True), 'ProtocolVersion': dbus.Int32(0),
                'RegisteredStatusNotifierItems': dbus.Array([s for s, _ in ITEMS], signature='s')}

class Notifications(dbus.service.Object):
    IFACE = 'org.freedesktop.Notifications'

    @dbus.service.method(IFACE, in_signature='susssasa{sv}i', out_signature='u')
    def Notify(self, app, rid, icon, summary, body, actions, hints, timeout):
        NOTICES.append((str(summary), str(body)))
        return len(NOTICES)

    @dbus.service.method(IFACE, out_signature='as')
    def GetCapabilities(self):
        return ['body']

    @dbus.service.method(IFACE, out_signature='ssss')
    def GetServerInformation(self):
        return ('fixture', 'c3', '1', '1.2')

_names = [dbus.service.BusName(n, BUS) for n in (Watcher.IFACE, Notifications.IFACE)]
_objs = [Watcher(BUS, '/StatusNotifierWatcher'), Notifications(BUS, '/org/freedesktop/Notifications')]

def pump(seconds):
    end = time.time() + seconds
    while time.time() < end:
        while GLib.MainContext.default().iteration(False):
            pass
        time.sleep(0.05)

def prop(name):
    service, path = ITEMS[-1]
    obj = BUS.get_object(service, path, introspect=False)
    return obj.Get('org.kde.StatusNotifierItem', name, dbus_interface=dbus.PROPERTIES_IFACE, signature='ss')

def menu_iface():
    obj = BUS.get_object(ITEMS[-1][0], prop('Menu'), introspect=False)
    return dbus.Interface(obj, 'com.canonical.dbusmenu')

def menu():
    """flat [(id, label, enabled)] of the whole tray menu, submenus included"""
    _, root = menu_iface().GetLayout(0, -1, dbus.Array([], signature='s'), signature='iias')
    out = []

    def walk(node):
        nid, props, children = node
        if 'label' in props:
            out.append((int(nid), str(props['label']).replace('__', '_'), bool(props.get('enabled', True))))
        for c in children:
            walk(c)
    walk(root)
    return out

def labels():
    return [l for _, l, _ in menu()]

def click(label):
    nid = next(i for i, l, _ in menu() if l == label)
    menu_iface().Event(nid, 'clicked', dbus.Int32(0, variant_level=1), dbus.UInt32(0), signature='isvu')

def icon():
    """name of the declared tray-*.png whose pixels the tray currently shows"""
    name, theme = str(prop('IconName')), str(prop('IconThemePath'))
    path = name if os.path.isabs(name) else os.path.join(theme, name + '.png')
    px = lambda p: Image.open(p).convert('RGBA').tobytes()
    shown = px(path)
    hit = [f[5:-4] for f in os.listdir(ICONS) if f.startswith('tray-') and px(os.path.join(ICONS, f)) == shown]
    return hit[0] if hit else 'unknown icon %s' % path

def expect(what, check, seconds=30):
    end = time.time() + seconds
    last = None
    while time.time() < end:
        pump(0.5)
        try:
            if check():
                print('ok   ' + what)
                return
        except Exception as e:  # the item or menu is being replaced
            last = e
    state = ''
    try:
        state = 'icon=%s menu=%s' % (icon(), labels())
    except Exception as e:
        state = 'no tray (%s)' % e
    sys.exit('FAIL %s | %s | notices=%s calls=%s | last error %s' % (what, state, NOTICES, CALLS, last))

def main():
    server = ThreadingHTTPServer(('127.0.0.1', 0), Api)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    home = tempfile.mkdtemp()
    env = dict(os.environ, HOME=home, XDG_CONFIG_HOME=home + '/.config', C3_STORE_API='http://127.0.0.1:%d' % server.server_port,
               NO_AT_BRIDGE='1', no_proxy='127.0.0.1')
    log = open(os.path.join(SHOTS, 'app.log'), 'w')
    app = subprocess.Popen([APP], env=env, stdout=log, stderr=subprocess.STDOUT)
    try:
        expect('tray item registers', lambda: ITEMS)
        expect('state: the failed item wins: head, icon, badge', lambda:
               'c3-store: failed (1)' in labels() and icon() == 'failed' and str(prop('XAyatanaLabel')) == '1')
        want = ['Open c3-store', 'Check now (fetch.now)', 'Download all available', 'Hosts (2)', 'alpha: 1 current, 1 failed',
                'beta: 1 current, 1 ready', 'Pending installs (1)', 'Install proxy on beta ...', 'Last errors (1)',
                'alpha/db: denied by registry', 'Pause checks', 'Quit']
        expect('menu: every entry', lambda: not [w for w in want if w not in labels()])
        assert any(l.startswith('Start at login: on') for l in labels()), 'autostart entry: %s' % labels()
        assert os.listdir(home + '/.config/autostart'), 'no autostart file written'
        print('ok   autostart enabled on first start')
        assert not NOTICES, 'notice on the first snapshot: %s' % NOTICES

        HOSTS['alpha'] = [item('web', 'behind', latest='sha256:b', ready=True), item('db', 'current')]
        click('Check now (fetch.now)')
        expect('check now calls fetch.now for both hosts', lambda: {('store.fetch.now', 'alpha'), ('store.fetch.now', 'beta')} <= set(CALLS))
        expect('state: the ready item is pending install', lambda: 'c3-store: install pending (gate) (1)' in labels() and icon() == 'pending')
        expect('notification: new build for alpha', lambda: any('alpha' in s + b and 'web' in s + b for s, b in NOTICES))

        click('Pause checks')
        expect('pause: state and icon', lambda: 'c3-store: checks paused' in labels() and icon() == 'paused' and 'Resume checks' in labels())
        expect('pause disables check and download', lambda: all(not on for _, l, on in menu() if l.startswith(('Check now', 'Download all'))))
        click('Resume checks')
        expect('resume', lambda: 'Pause checks' in labels() and icon() == 'pending')

        click('Open c3-store')
        pump(5)
        subprocess.run(['import', '-window', 'root', os.path.join(SHOTS, 'window.png')], check=False)
        click('Quit')
        expect('quit ends the app', lambda: app.poll() is not None)
    finally:
        if app.poll() is None:
            app.kill()
        log.close()
        print(open(os.path.join(SHOTS, 'app.log')).read()[-2000:])

main()
