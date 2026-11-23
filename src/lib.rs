//! Pure subscription conversion and encoding.

use base64::{engine::general_purpose::STANDARD, Engine};

mod convert;
pub use convert::{convert_profiles, Conversion, ProfileEvent};
pub mod fetch;
pub mod refresh;
pub mod serve;
pub mod state;
pub mod token_admin;

/// Supported subscription output encodings.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Format {
    Plain,
    Base64,
}

/// Encode ordered links using the reference implementation's trailing newline.
pub fn encode_links(links: &[String], format: Format) -> String {
    let plain = format!("{}\n", links.join("\n"));
    match format {
        Format::Plain => plain,
        Format::Base64 => format!("{}\n", STANDARD.encode(plain)),
    }
}

#[cfg(test)]
mod tests {
    use super::{convert_profiles, encode_links, Format};
    use serde_json::Value;

    #[test]
    fn encodes_the_trailing_newline_in_both_formats() {
        let links = vec!["one".to_owned(), "two".to_owned()];
        assert_eq!(encode_links(&links, Format::Plain), "one\ntwo\n");
        assert_eq!(encode_links(&links, Format::Base64), "b25lCnR3bwo=\n");
    }

    #[test]
    fn converts_public_corpus_and_rejection_fixtures() {
        for (input, plain, skipped) in [
            (
                include_str!("../benchmarks/fixtures/initial.json"),
                include_str!("../benchmarks/fixtures/initial.plain"),
                include_str!("../benchmarks/fixtures/initial.skips.json"),
            ),
            (
                include_str!("../benchmarks/fixtures/updated.json"),
                include_str!("../benchmarks/fixtures/updated.plain"),
                include_str!("../benchmarks/fixtures/updated.skips.json"),
            ),
            (
                include_str!("../benchmarks/fixtures/rejections.json"),
                include_str!("../benchmarks/fixtures/rejections.plain"),
                include_str!("../benchmarks/fixtures/rejections.skips.json"),
            ),
        ] {
            let profiles: Vec<Value> = serde_json::from_str(input).expect("valid fixture");
            let expected: Vec<(String, String)> =
                serde_json::from_str(skipped).expect("valid skip fixture");
            let result = convert_profiles(&profiles);
            assert_eq!(result.skipped, expected);
            assert_eq!(encode_links(&result.links, Format::Plain), plain);
        }
    }
}
