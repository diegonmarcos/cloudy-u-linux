use my_konsole_engine::Token;
use std::net::{SocketAddr, TcpStream};
use std::time::{Duration, Instant};
use tungstenite::{Message, WebSocket};

pub const TOKEN: &str = "not-a-secret-test-token";

/// An engine on a free loopback port, with TOKEN as its secret.
pub fn serve() -> SocketAddr {
    let server = my_konsole_engine::bind("127.0.0.1:0", Token::new(TOKEN)).expect("bind");
    let addr = server.local_addr().expect("local addr");
    std::thread::spawn(move || server.run());
    addr
}

// our own TcpStream (not tungstenite::connect's MaybeTlsStream) so a read
// timeout is set before the ws handshake.
pub fn connect(addr: SocketAddr) -> WebSocket<TcpStream> {
    let tcp = TcpStream::connect(addr).expect("tcp connect");
    tcp.set_read_timeout(Some(Duration::from_millis(200))).ok();
    tungstenite::client(format!("ws://{addr}"), tcp).expect("ws handshake").0
}

pub fn send(ws: &mut WebSocket<TcpStream>, op: serde_json::Value) {
    // a rejected peer may already have closed; that is not the test's failure
    let _ = ws.send(Message::Text(op.to_string().into()));
}

pub fn authed(addr: SocketAddr) -> WebSocket<TcpStream> {
    let mut ws = connect(addr);
    send(&mut ws, serde_json::json!({"op":"auth","token":TOKEN}));
    ws
}

/// Text frames until `done` matches one, the peer closes, or `secs` pass.
pub fn read_until(ws: &mut WebSocket<TcpStream>, secs: u64, done: impl Fn(&str) -> bool) -> (bool, bool) {
    let deadline = Instant::now() + Duration::from_secs(secs);
    while Instant::now() < deadline {
        match ws.read() {
            Ok(Message::Text(txt)) if done(&txt) => return (true, false),
            Ok(_) => {}
            Err(tungstenite::Error::Io(e))
                if matches!(e.kind(), std::io::ErrorKind::WouldBlock | std::io::ErrorKind::TimedOut) => {}
            Err(_) => return (false, true),
        }
    }
    (false, false)
}
