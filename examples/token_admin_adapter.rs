//! Isolated-path adapter for the external compatibility suite.

use std::{env, path::Path, process::ExitCode};

fn main() -> ExitCode {
    let mut args = env::args().skip(1);
    let Some(directory) = args.next() else {
        eprintln!("A state directory is required");
        return ExitCode::from(2);
    };
    let args: Vec<_> = args.collect();
    ExitCode::from(liberty_converter::token_admin::run(
        &args,
        &Path::new(&directory).join("clients.json"),
        &env::var("SUBSCRIPTION_DOMAIN").unwrap_or_default(),
    ))
}
