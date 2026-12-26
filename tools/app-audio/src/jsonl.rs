// Copyright 2026 Iblis Lin <iblis@apache.org>
// SPDX-License-Identifier: Apache-2.0
//! One-line JSON objects, written by hand: the helper prints a handful of flat objects, so a
//! JSON crate would be a dependency for nothing.

/// Escape `s` as the inside of a JSON string literal (no surrounding quotes).
pub fn escape(s: &str) -> String {
    let mut out = String::with_capacity(s.len() + 2);
    for c in s.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if (c as u32) < 0x20 => out.push_str(&format!("\\u{:04x}", c as u32)),
            c => out.push(c),
        }
    }
    out
}

/// A flat JSON object under construction; `finish` gives the one-line text.
#[derive(Default)]
pub struct Obj {
    parts: Vec<String>,
}

impl Obj {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn str(mut self, key: &str, value: &str) -> Self {
        self.parts.push(format!("\"{}\":\"{}\"", escape(key), escape(value)));
        self
    }

    pub fn num(mut self, key: &str, value: u64) -> Self {
        self.parts.push(format!("\"{}\":{}", escape(key), value));
        self
    }

    pub fn bool(mut self, key: &str, value: bool) -> Self {
        self.parts.push(format!("\"{}\":{}", escape(key), value));
        self
    }

    /// `json` as it is.
    pub fn raw(mut self, key: &str, json: &str) -> Self {
        self.parts.push(format!("\"{}\":{}", escape(key), json));
        self
    }

    pub fn opt_num(self, key: &str, value: Option<u64>) -> Self {
        match value {
            Some(v) => self.num(key, v),
            None => self.raw(key, "null"),
        }
    }

    pub fn finish(self) -> String {
        format!("{{{}}}", self.parts.join(","))
    }
}

/// An array of texts that are JSON already.
pub fn array(items: impl Iterator<Item = String>) -> String {
    format!("[{}]", items.collect::<Vec<_>>().join(","))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn escapes_quote_backslash_and_control_characters() {
        assert_eq!(escape("a\"b\\c\n\t\u{1}"), "a\\\"b\\\\c\\n\\t\\u0001");
    }

    #[test]
    fn leaves_non_ascii_text_alone() {
        assert_eq!(escape("音訊.exe"), "音訊.exe");
    }

    #[test]
    fn builds_a_flat_object() {
        let line = Obj::new()
            .str("event", "error")
            .num("pid", 42)
            .bool("ok", false)
            .opt_num("started", None)
            .str("name", "a\"b")
            .finish();
        assert_eq!(line, r#"{"event":"error","pid":42,"ok":false,"started":null,"name":"a\"b"}"#);
    }

    #[test]
    fn a_list_of_objects() {
        let list = |n: u64| array((1..=n).map(|i| Obj::new().opt_num("pid", Some(i)).finish()));
        assert_eq!(Obj::new().raw("programs", &list(2)).finish(), r#"{"programs":[{"pid":1},{"pid":2}]}"#);
        assert_eq!(list(0), "[]");
    }

    #[test]
    fn an_empty_object_is_braces() {
        assert_eq!(Obj::new().finish(), "{}");
    }
}
