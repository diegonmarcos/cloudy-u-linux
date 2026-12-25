// my-konsole-engine: blocking WebSocket PTY server over pty-core. No tauri/webkitgtk deps.
//
// Fail closed (#2362): a connection here is a shell, so the engine does not start
// without a token, on any address, and nothing is spawned for a connection until
// its first frame has proved it holds that token. No flag turns this off. The
// token is the only auth backend there is; it is never logged.
use pty_core::{PtyBroker, PtyEvent};
use serde::{Deserialize, Serialize};
use std::io::ErrorKind;
use std::net::{SocketAddr, TcpListener, TcpStream};
use std::sync::{mpsc, Arc};
use std::time::{Duration, Instant};
use tungstenite::{accept, Message, WebSocket};

/// How long a connection may stay open without authenticating.
const AUTH_DEADLINE: Duration = Duration::from_secs(10);

/// The shared secret. Deliberately neither Debug nor Display.
pub struct Token(String);

impl Token {
    /// A blank value is no token at all.
    pub fn new(raw: &str) -> Option<Token> {
        Some(raw.trim()).filter(|t| !t.is_empty()).map(|t| Token(t.to_string()))
    }

    // no early exit on the first differing byte
    fn matches(&self, candidate: &str) -> bool {
        let (a, b) = (self.0.as_bytes(), candidate.as_bytes());
        a.len() == b.len() && a.iter().zip(b).fold(0u8, |d, (x, y)| d | (x ^ y)) == 0
    }
}

/// The token from MYK_ENGINE_TOKEN (`var`), else from the file named by
/// MYK_ENGINE_TOKEN_FILE (`file`, where the SOPS secret is decrypted to).
pub fn load_token(var: Option<String>, file: Option<String>) -> Result<Option<Token>, String> {
    if let Some(token) = var.as_deref().and_then(Token::new) {
        return Ok(Some(token));
    }
    match file {
        Some(path) => std::fs::read_to_string(&path)
            .map(|raw| Token::new(&raw))
            .map_err(|e| format!("cannot read MYK_ENGINE_TOKEN_FILE {path}: {}", e.kind())),
        None => Ok(None),
    }
}

// client -> server, tagged by "op"
#[derive(Deserialize)]
#[serde(tag = "op", rename_all = "lowercase")]
enum ClientOp {
    Start {
        id: String,
        cols: u16,
        rows: u16,
        cwd: Option<String>,
    },
    Write {
        id: String,
        data: String,
    },
    Resize {
        id: String,
        cols: u16,
        rows: u16,
    },
    Kill {
        id: String,
    },
    Auth {
        token: String,
    },
    #[serde(rename = "fs_list")]
    FsList {
        rid: u64,
        path: String,
    },
    #[serde(rename = "fs_read")]
    FsRead {
        rid: u64,
        path: String,
    },
    #[serde(rename = "fs_write")]
    FsWrite {
        rid: u64,
        path: String,
        content: String,
    },
}

// server -> client, tagged by "ev"
#[derive(Serialize)]
#[serde(tag = "ev", rename_all = "lowercase")]
enum ServerEv {
    Output { id: String, data: String },
    Exit { id: String },
    Error { error: String },
    #[serde(rename = "fs_result")]
    FsResult {
        rid: u64,
        ok: bool,
        #[serde(skip_serializing_if = "Option::is_none")]
        entries: Option<Vec<pty_core::fs::FsEntry>>,
        #[serde(skip_serializing_if = "Option::is_none")]
        content: Option<String>,
        #[serde(skip_serializing_if = "Option::is_none")]
        error: Option<String>,
    },
}

impl ServerEv {
    fn fs_ok(rid: u64, entries: Option<Vec<pty_core::fs::FsEntry>>, content: Option<String>) -> Self {
        ServerEv::FsResult { rid, ok: true, entries, content, error: None }
    }
    fn fs_err(rid: u64, error: String) -> Self {
        ServerEv::FsResult { rid, ok: false, entries: None, content: None, error: Some(error) }
    }
}

/// A bound, authenticating server. `bind` is the only way to get one.
pub struct Server {
    listener: TcpListener,
    token: Arc<Token>,
}

/// Bind `addr`, loopback or not, only with auth configured. The loopback-only
/// default lives in main(), not here.
pub fn bind(addr: &str, token: Option<Token>) -> Result<Server, String> {
    let token = token.ok_or_else(|| {
        format!("no auth for {addr}: set MYK_ENGINE_TOKEN or MYK_ENGINE_TOKEN_FILE")
    })?;
    let listener = TcpListener::bind(addr).map_err(|e| format!("bind {addr}: {e}"))?;
    Ok(Server { listener, token: Arc::new(token) })
}

impl Server {
    pub fn local_addr(&self) -> std::io::Result<SocketAddr> {
        self.listener.local_addr()
    }

    /// Blocking accept loop; one thread per connection.
    pub fn run(self) {
        for stream in self.listener.incoming() {
            let stream = match stream {
                Ok(s) => s,
                Err(_) => continue,
            };
            let token = Arc::clone(&self.token);
            std::thread::spawn(move || handle_conn(stream, &token));
        }
    }
}

/// True once the first data frame is a matching auth op. Anything else gets an
/// error frame and the connection is closed.
fn authenticate(ws: &mut WebSocket<TcpStream>, token: &Token) -> bool {
    let deadline = Instant::now() + AUTH_DEADLINE;
    while Instant::now() < deadline {
        match ws.read() {
            Ok(Message::Text(txt)) => match serde_json::from_str(txt.as_ref()) {
                Ok(ClientOp::Auth { token: t }) if token.matches(&t) => return true,
                _ => break,
            },
            Ok(Message::Binary(_)) => break,
            Ok(Message::Close(_)) => return false,
            Ok(_) => {} // ping/pong
            Err(tungstenite::Error::Io(e))
                if e.kind() == ErrorKind::WouldBlock || e.kind() == ErrorKind::TimedOut => {}
            Err(_) => return false,
        }
    }
    reject(ws);
    false
}

fn reject(ws: &mut WebSocket<TcpStream>) {
    let ev = ServerEv::Error { error: "unauthorized".to_string() };
    if let Ok(json) = serde_json::to_string(&ev) {
        let _ = ws.send(Message::Text(json.into()));
    }
    let _ = ws.close(None);
    // read out what the client already sent: closing on unread data resets the
    // socket and can lose the error frame.
    let deadline = Instant::now() + Duration::from_secs(1);
    while Instant::now() < deadline {
        match ws.read() {
            Ok(_) => {}
            Err(tungstenite::Error::Io(e))
                if e.kind() == ErrorKind::WouldBlock || e.kind() == ErrorKind::TimedOut => {}
            Err(_) => break,
        }
    }
}

fn handle_conn(stream: TcpStream, token: &Token) {
    let mut ws = match accept(stream) {
        Ok(w) => w,
        Err(_) => return,
    };
    // ponytail: tungstenite's WebSocket doesn't split cleanly into independent
    // read/write halves, so instead of Arc<Mutex<..>> + separate threads we run a
    // single-threaded select loop: short read timeout on the socket, try an inbound
    // read, then drain whatever pty output piled up on the mpsc channel this tick.
    if ws
        .get_mut()
        .set_read_timeout(Some(Duration::from_millis(200)))
        .is_err()
    {
        return;
    }

    // before the broker exists: an unauthenticated connection has nothing to spawn with.
    if !authenticate(&mut ws, token) {
        return;
    }

    let broker = Arc::new(PtyBroker::new()); // ponytail: one broker per connection = per frontend instance
    let (tx, rx) = mpsc::channel::<String>();

    loop {
        while let Ok(json) = rx.try_recv() {
            if ws.send(Message::Text(json.into())).is_err() {
                return;
            }
        }

        match ws.read() {
            Ok(Message::Text(txt)) => {
                let op: ClientOp = match serde_json::from_str(txt.as_ref()) {
                    Ok(o) => o,
                    Err(_) => continue,
                };
                match op {
                    ClientOp::Auth { .. } => {} // already authed, no-op
                    ClientOp::Start {
                        id,
                        cols,
                        rows,
                        cwd,
                    } => {
                        let tx2 = tx.clone();
                        let _ = broker.start(id, cols, rows, cwd, move |ev| {
                            let ev = match ev {
                                PtyEvent::Output { id, data } => ServerEv::Output { id, data },
                                PtyEvent::Exit { id } => ServerEv::Exit { id },
                            };
                            if let Ok(json) = serde_json::to_string(&ev) {
                                let _ = tx2.send(json);
                            }
                        });
                    }
                    ClientOp::Write { id, data } => {
                        let _ = broker.write(&id, &data);
                    }
                    ClientOp::Resize { id, cols, rows } => {
                        let _ = broker.resize(&id, cols, rows);
                    }
                    ClientOp::Kill { id } => broker.kill(&id),
                    ClientOp::FsList { rid, path } => {
                        let ev = match pty_core::fs::list_dir(&path) {
                            Ok(entries) => ServerEv::fs_ok(rid, Some(entries), None),
                            Err(e) => ServerEv::fs_err(rid, e),
                        };
                        if let Ok(json) = serde_json::to_string(&ev) {
                            let _ = tx.send(json);
                        }
                    }
                    ClientOp::FsRead { rid, path } => {
                        let ev = match pty_core::fs::read_file(&path) {
                            Ok(content) => ServerEv::fs_ok(rid, None, Some(content)),
                            Err(e) => ServerEv::fs_err(rid, e),
                        };
                        if let Ok(json) = serde_json::to_string(&ev) {
                            let _ = tx.send(json);
                        }
                    }
                    ClientOp::FsWrite { rid, path, content } => {
                        let ev = match pty_core::fs::write_file(&path, &content) {
                            Ok(()) => ServerEv::fs_ok(rid, None, None),
                            Err(e) => ServerEv::fs_err(rid, e),
                        };
                        if let Ok(json) = serde_json::to_string(&ev) {
                            let _ = tx.send(json);
                        }
                    }
                }
            }
            Ok(Message::Close(_)) => return,
            Ok(_) => {} // ignore binary/ping/pong frames
            Err(tungstenite::Error::Io(e))
                if e.kind() == ErrorKind::WouldBlock || e.kind() == ErrorKind::TimedOut =>
            {
                // no inbound frame this tick; loop back and drain outbound queue again
            }
            Err(_) => return,
        }
        // `broker` (Arc) drops when the last clone goes away on return, which kills its PTYs.
    }
}
