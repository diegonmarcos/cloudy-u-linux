// #2362: the engine fails closed. tests/mutants.sh breaks each rule in turn and
// requires this suite to go red.
mod common;

use common::*;
use my_konsole_engine::{bind, load_token, Token};
use serde_json::json;
use std::io::{BufRead, BufReader, Read};
use std::path::PathBuf;
use std::process::{Command, Stdio};
use std::sync::Once;
use std::time::{Duration, Instant};

fn scratch(name: &str) -> PathBuf {
    let dir = std::env::temp_dir().join(format!("myk_auth_{}_{name}", std::process::id()));
    let _ = std::fs::remove_dir_all(&dir);
    std::fs::create_dir_all(&dir).unwrap();
    dir
}

/// Make every shell the engine spawns leave a `spawned` file in its cwd.
fn marker_shell() {
    static ONCE: Once = Once::new();
    ONCE.call_once(|| {
        use std::os::unix::fs::PermissionsExt;
        let path = scratch("shell").join("shell.sh");
        std::fs::write(&path, "#!/bin/sh\n: > \"$PWD/spawned\"\nexec /bin/sh\n").unwrap();
        std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o755)).unwrap();
        std::env::set_var("MYK_SHELL", path);
    });
}

fn wait_for(path: &PathBuf, secs: u64) -> bool {
    let deadline = Instant::now() + Duration::from_secs(secs);
    while Instant::now() < deadline {
        if path.exists() {
            return true;
        }
        std::thread::sleep(Duration::from_millis(50));
    }
    false
}

/// Send `first` (if any) then a start op; expect an error frame, a close, and no shell.
fn assert_rejected(name: &str, first: Option<serde_json::Value>) {
    marker_shell();
    let dir = scratch(name);
    let mut ws = connect(serve());
    if let Some(op) = first {
        send(&mut ws, op);
    }
    send(&mut ws, json!({"op":"start","id":"t","cols":80,"rows":24,"cwd":dir}));

    let (got_error, _) = read_until(&mut ws, 3, |t| t.contains("\"ev\":\"error\"") && t.contains("unauthorized"));
    assert!(got_error, "{name}: expected an unauthorized error frame");
    let (_, closed) = read_until(&mut ws, 3, |_| false);
    assert!(closed, "{name}: expected the connection to be closed");
    assert!(!wait_for(&dir.join("spawned"), 1), "{name}: a process was spawned");
}

#[test]
fn no_token_refuses_to_start_on_any_address() {
    for addr in ["127.0.0.1:0", "[::1]:0", "0.0.0.0:0", "[::]:0"] {
        let err = bind(addr, None).err().unwrap_or_else(|| panic!("{addr}: started without auth"));
        assert!(err.contains("no auth"), "{addr}: {err}");
    }
}

#[test]
fn blank_token_is_no_token() {
    for raw in ["", "   ", "\n"] {
        assert!(Token::new(raw).is_none(), "{raw:?} accepted as a token");
        assert!(load_token(Some(raw.into()), None).unwrap().is_none());
    }
    assert!(load_token(None, None).unwrap().is_none());
    assert!(load_token(None, Some("/nonexistent/myk-token".into())).is_err());
}

#[test]
fn token_file_is_a_source() {
    let file = scratch("file").join("token");
    std::fs::write(&file, format!("{TOKEN}\n")).unwrap();
    let token = load_token(None, Some(file.to_string_lossy().into_owned())).unwrap();
    assert!(token.is_some());
    assert!(bind("127.0.0.1:0", token).is_ok());
}

#[test]
fn start_without_auth_is_rejected() {
    assert_rejected("noauth", None);
}

#[test]
fn wrong_token_is_rejected() {
    assert_rejected("wrong", Some(json!({"op":"auth","token":"wrong-token"})));
    let same_length = "x".repeat(TOKEN.len());
    assert_rejected("samelen", Some(json!({"op":"auth","token":same_length})));
    assert_rejected("prefix", Some(json!({"op":"auth","token":&TOKEN[..8]})));
    assert_rejected("empty", Some(json!({"op":"auth","token":""})));
}

#[test]
fn right_token_opens_a_session() {
    marker_shell();
    let dir = scratch("right");
    let mut ws = authed(serve());
    send(&mut ws, json!({"op":"start","id":"t","cols":80,"rows":24,"cwd":dir}));
    assert!(wait_for(&dir.join("spawned"), 5), "no shell for the right token");
    send(&mut ws, json!({"op":"kill","id":"t"}));
}

#[test]
fn binary_refuses_to_start_without_a_token_whatever_the_flags() {
    for args in [&[][..], &["--no-auth"], &["--insecure", "--no-token"]] {
        for addr in ["127.0.0.1:0", "0.0.0.0:0"] {
            let mut child = Command::new(env!("CARGO_BIN_EXE_my-konsole-engine"))
                .args(args)
                .env_clear()
                .env("MYK_ENGINE_ADDR", addr)
                .stderr(Stdio::piped())
                .spawn()
                .unwrap();
            let deadline = Instant::now() + Duration::from_secs(5);
            let status = loop {
                if let Some(s) = child.try_wait().unwrap() {
                    break Some(s);
                }
                if Instant::now() > deadline {
                    child.kill().unwrap();
                    break None;
                }
                std::thread::sleep(Duration::from_millis(50));
            };
            let mut err = String::new();
            child.stderr.take().unwrap().read_to_string(&mut err).unwrap();
            assert!(matches!(status, Some(s) if !s.success()), "{args:?} {addr}: kept running: {err}");
            assert!(err.contains("refusing to start"), "{err}");
        }
    }
}

#[test]
fn binary_never_logs_the_token_nor_hands_it_to_the_shell() {
    let mut child = Command::new(env!("CARGO_BIN_EXE_my-konsole-engine"))
        .env_clear()
        .env("MYK_ENGINE_ADDR", "127.0.0.1:0")
        .env("MYK_ENGINE_TOKEN", TOKEN)
        .env("MYK_SHELL", "/bin/sh")
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap();
    let mut stderr = BufReader::new(child.stderr.take().unwrap());
    let mut banner = String::new();
    stderr.read_line(&mut banner).unwrap();
    let addr: std::net::SocketAddr = banner.trim().rsplit(' ').next().unwrap().parse().expect("listening line");

    let mut ws = authed(addr);
    send(&mut ws, json!({"op":"start","id":"t","cols":80,"rows":24,"cwd":null}));
    send(&mut ws, json!({"op":"write","id":"t","data":"echo \"T=[$MYK_ENGINE_TOKEN]\"\r"}));
    let (empty_in_shell, _) = read_until(&mut ws, 5, |t| t.contains("T=[]"));
    send(&mut ws, json!({"op":"kill","id":"t"}));

    child.kill().unwrap();
    child.wait().unwrap();
    let mut logged = banner;
    stderr.read_to_string(&mut logged).unwrap();
    child.stdout.take().unwrap().read_to_string(&mut logged).unwrap();
    assert!(empty_in_shell, "the spawned shell can see MYK_ENGINE_TOKEN");
    assert!(!logged.contains(TOKEN), "the token was logged");
}
