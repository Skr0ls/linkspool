//! Exercise state interoperability from the external contract suite.

use liberty_converter::state::{read_state, write_state, StateLock};
use std::env;
use std::io::{self, Write};
use std::path::Path;
use std::process::ExitCode;

fn main() -> ExitCode {
    let args: Vec<_> = env::args().skip(1).collect();
    match args.as_slice() {
        [command, path] if command == "try-lock" => {
            if StateLock::acquire(Path::new(path), false).is_ok() {
                ExitCode::SUCCESS
            } else {
                ExitCode::from(1)
            }
        }
        [command, path] if command == "hold-lock" => {
            let Ok(_guard) = StateLock::acquire(Path::new(path), true) else {
                return ExitCode::from(1);
            };
            println!("locked");
            if io::stdout().flush().is_err() {
                return ExitCode::from(1);
            }
            let mut input = String::new();
            if io::stdin().read_line(&mut input).is_err() {
                return ExitCode::from(1);
            }
            ExitCode::SUCCESS
        }
        [command, source, target] if command == "copy" => {
            match read_state(Path::new(source))
                .and_then(|value| write_state(Path::new(target), &value))
            {
                Ok(()) => ExitCode::SUCCESS,
                Err(_) => ExitCode::from(1),
            }
        }
        _ => ExitCode::from(2),
    }
}
