use sha2::{Digest, Sha256};
use similar::TextDiff;

const MAX_CONTENT_CHARS: usize = 500_000;
const MAX_DIFF_CHARS: usize = 200_000;

pub fn truncate_chars(text: &str, limit: usize) -> String {
    if text.chars().count() <= limit {
        return text.to_string();
    }
    let mut result: String = text.chars().take(limit).collect();
    result.push_str("\n...[truncated]");
    result
}

pub fn content_hash(content: &str) -> String {
    let digest = Sha256::digest(content.as_bytes());
    format!("{digest:x}")
}

pub fn limit_content(content: &str) -> String {
    truncate_chars(content, MAX_CONTENT_CHARS)
}

pub fn unified_diff(previous: &str, current: &str) -> String {
    let diff = TextDiff::from_lines(previous, current);
    let rendered = diff
        .unified_diff()
        .context_radius(3)
        .header("previous", "current")
        .to_string();
    truncate_chars(&rendered, MAX_DIFF_CHARS)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn hash_is_stable() {
        assert_eq!(
            content_hash("hello"),
            "2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824"
        );
    }

    #[test]
    fn diff_contains_changed_lines() {
        let diff = unified_diff("one\ntwo\nthree\n", "one\nTWO\nthree\n");
        assert!(diff.contains("-two"));
        assert!(diff.contains("+TWO"));
        assert!(!diff.contains("-one"));
    }
}
