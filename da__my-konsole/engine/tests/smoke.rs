// integration smoke test: start the engine in-process, drive a real PTY over ws.
mod common;

use std::time::{Duration, Instant};
use tungstenite::Message;

#[test]
fn smoke_start_write_output() {

    let mut ws = common::authed(common::serve());

    ws.send(Message::Text(
        r#"{"op":"start","id":"t","cols":80,"rows":24,"cwd":null}"#.into(),
    ))
    .unwrap();
    ws.send(Message::Text(
        r#"{"op":"write","id":"t","data":"echo HELLO_ENGINE\r"}"#.into(),
    ))
    .unwrap();

    let deadline = Instant::now() + Duration::from_secs(2);
    let mut found = false;
    while Instant::now() < deadline && !found {
        match ws.read() {
            Ok(Message::Text(txt)) => {
                if txt.contains("HELLO_ENGINE") && txt.contains("\"ev\":\"output\"") {
                    found = true;
                }
            }
            Ok(_) => {}
            Err(_) => {} // read timeout / would-block; keep polling until deadline
        }
    }

    ws.send(Message::Text(r#"{"op":"kill","id":"t"}"#.into()))
        .ok();
    assert!(found, "expected an output frame containing HELLO_ENGINE");
}

#[test]
fn smoke_fs_write_read() {

    let mut ws = common::authed(common::serve());

    let path = std::env::temp_dir().join(format!("myk_engine_fs_test_{}.txt", std::process::id()));
    let path_str = path.to_string_lossy().into_owned();

    let write_req = serde_json::json!({"op":"fs_write","rid":1,"path":path_str,"content":"HELLO_FS"});
    ws.send(Message::Text(write_req.to_string().into())).unwrap();

    let deadline = Instant::now() + Duration::from_secs(2);
    let mut write_ok = false;
    while Instant::now() < deadline && !write_ok {
        match ws.read() {
            Ok(Message::Text(txt)) => {
                if txt.contains("\"ev\":\"fs_result\"") && txt.contains("\"rid\":1") && txt.contains("\"ok\":true")
                {
                    write_ok = true;
                }
            }
            Ok(_) => {}
            Err(_) => {}
        }
    }
    assert!(write_ok, "expected ok fs_result for fs_write");

    let read_req = serde_json::json!({"op":"fs_read","rid":2,"path":path_str});
    ws.send(Message::Text(read_req.to_string().into())).unwrap();

    let deadline = Instant::now() + Duration::from_secs(2);
    let mut read_ok = false;
    while Instant::now() < deadline && !read_ok {
        match ws.read() {
            Ok(Message::Text(txt)) => {
                if txt.contains("\"ev\":\"fs_result\"") && txt.contains("\"rid\":2") && txt.contains("HELLO_FS") {
                    read_ok = true;
                }
            }
            Ok(_) => {}
            Err(_) => {}
        }
    }
    assert!(read_ok, "expected fs_result containing HELLO_FS for fs_read");

    std::fs::remove_file(&path).ok();
}
