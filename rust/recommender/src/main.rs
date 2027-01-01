fn main() {
    if let Err(error) = llm_lan_server_recommend::run(std::env::args().skip(1).collect(), false) {
        eprintln!("{error}");
        std::process::exit(if error.starts_with("Unknown option") {
            2
        } else {
            1
        });
    }
}
