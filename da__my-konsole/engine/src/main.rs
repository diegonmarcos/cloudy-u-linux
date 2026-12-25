// entry point: addr from env (loopback-only default), token from env or secret
// file, run the blocking ws server. Arguments are not read: nothing disables auth.
fn main() {
    let addr = std::env::var("MYK_ENGINE_ADDR").unwrap_or_else(|_| "127.0.0.1:7333".to_string());
    let var = std::env::var("MYK_ENGINE_TOKEN").ok();
    // the shells spawned here inherit this environment; keep the token out of them.
    std::env::remove_var("MYK_ENGINE_TOKEN");
    let file = std::env::var("MYK_ENGINE_TOKEN_FILE").ok();

    let server = my_konsole_engine::load_token(var, file)
        .and_then(|token| my_konsole_engine::bind(&addr, token));
    match server {
        Ok(server) => {
            if let Ok(local) = server.local_addr() {
                eprintln!("my-konsole-engine: listening on {local}");
            }
            server.run();
        }
        Err(e) => {
            eprintln!("my-konsole-engine: refusing to start: {e}");
            std::process::exit(1);
        }
    }
}
