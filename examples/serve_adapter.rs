//! Isolated paths and bind address for the external HTTP contract suite.

use liberty_converter::serve::{run, Paths};
use std::{env, net::SocketAddr, path::Path, process::ExitCode};

fn main() -> ExitCode {
    let args: Vec<_> = env::args().skip(1).collect();
    let [directory, port] = args.as_slice() else {
        return ExitCode::from(2);
    };
    let Ok(port) = port.parse::<u16>() else {
        return ExitCode::from(2);
    };
    let directory = Path::new(directory);
    let paths = Paths {
        snapshot: directory.join("snapshot.json"),
        status: directory.join("refresh.json"),
        tokens: directory.join("clients.json"),
    };
    match run(paths, SocketAddr::from(([127, 0, 0, 1], port))) {
        Ok(()) => ExitCode::SUCCESS,
        Err(error) => {
            eprintln!("{error}");
            ExitCode::from(1)
        }
    }
}
