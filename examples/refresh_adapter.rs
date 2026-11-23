//! Isolated-path adapter for refresh compatibility tests.

use liberty_converter::refresh::{fetch_child, run, Paths};
use std::{env, path::Path, process::ExitCode};

fn main() -> ExitCode {
    let args: Vec<_> = env::args().skip(1).collect();
    match args.as_slice() {
        [command, path] if command == "__refresh-fetch" => {
            ExitCode::from(fetch_child(Path::new(path)))
        }
        [directory] => {
            let directory = Path::new(directory);
            run(Paths {
                url: directory.join("liberty_url"),
                snapshot: directory.join("snapshot.json"),
                status: directory.join("refresh.json"),
            })
        }
        _ => ExitCode::from(2),
    }
}
