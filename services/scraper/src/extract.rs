use scraper::{Html, Selector};
use thiserror::Error;

#[derive(Debug, Error)]
pub enum ExtractError {
    #[error("invalid CSS selector")]
    InvalidSelector,
    #[error("selector did not match any element")]
    SelectorNotFound,
    #[error("extracted page content is empty")]
    EmptyContent,
}

#[derive(Debug)]
pub struct Extracted {
    pub title: String,
    pub text: String,
}

const SKIP_TAGS: &[&str] = &[
    "script", "style", "noscript", "svg", "template", "canvas", "iframe", "object",
];

const BLOCK_TAGS: &[&str] = &[
    "address",
    "article",
    "aside",
    "blockquote",
    "br",
    "dd",
    "div",
    "dl",
    "dt",
    "fieldset",
    "figcaption",
    "figure",
    "footer",
    "form",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "header",
    "hr",
    "li",
    "main",
    "nav",
    "ol",
    "p",
    "pre",
    "section",
    "table",
    "tr",
    "ul",
];

const CELL_TAGS: &[&str] = &["td", "th"];

fn collect_text(node: ego_tree::NodeRef<'_, scraper::node::Node>, out: &mut String) {
    match node.value() {
        scraper::node::Node::Text(text) => out.push_str(&text.text),
        scraper::node::Node::Element(element) => {
            let name = element.name();
            if SKIP_TAGS.contains(&name) {
                return;
            }
            let is_block = BLOCK_TAGS.contains(&name);
            if is_block {
                out.push('\n');
            }
            for child in node.children() {
                collect_text(child, out);
            }
            if CELL_TAGS.contains(&name) {
                out.push('\t');
            }
            if is_block {
                out.push('\n');
            }
        }
        _ => {
            for child in node.children() {
                collect_text(child, out);
            }
        }
    }
}

fn normalize(raw: &str) -> String {
    let mut lines: Vec<String> = Vec::new();
    for line in raw.lines() {
        let cleaned = line.split_whitespace().collect::<Vec<_>>().join(" ");
        if !cleaned.is_empty() {
            lines.push(cleaned);
        }
    }
    lines.join("\n")
}

pub fn extract(html: &str, selector: Option<&str>) -> Result<Extracted, ExtractError> {
    let document = Html::parse_document(html);

    let title_selector = Selector::parse("title").expect("static selector");
    let title = document
        .select(&title_selector)
        .next()
        .map(|element| {
            element
                .text()
                .collect::<Vec<_>>()
                .join(" ")
                .split_whitespace()
                .collect::<Vec<_>>()
                .join(" ")
        })
        .unwrap_or_default();

    let mut raw = String::new();
    match selector {
        Some(css) => {
            let parsed = Selector::parse(css).map_err(|_| ExtractError::InvalidSelector)?;
            let element = document
                .select(&parsed)
                .next()
                .ok_or(ExtractError::SelectorNotFound)?;
            collect_text(*element, &mut raw);
        }
        None => {
            let body_selector = Selector::parse("body").expect("static selector");
            let root = document
                .select(&body_selector)
                .next()
                .unwrap_or_else(|| document.root_element());
            collect_text(*root, &mut raw);
        }
    }

    let text = normalize(&raw);
    if text.is_empty() {
        return Err(ExtractError::EmptyContent);
    }

    Ok(Extracted { title, text })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn extracts_visible_text_and_skips_scripts() {
        let html = r#"
            <html><head><title>  Example   Page </title>
            <style>.x { color: red; }</style></head>
            <body>
              <h1>Hello</h1>
              <script>alert('x')</script>
              <p>World   from <b>Rust</b></p>
            </body></html>
        "#;
        let result = extract(html, None).unwrap();
        assert_eq!(result.title, "Example Page");
        assert_eq!(result.text, "Hello\nWorld from Rust");
    }

    #[test]
    fn supports_css_selector() {
        let html = r#"
            <html><body>
              <div id="price">100 USD</div>
              <div id="other">ignore</div>
            </body></html>
        "#;
        let result = extract(html, Some("#price")).unwrap();
        assert_eq!(result.text, "100 USD");
    }

    #[test]
    fn reports_missing_selector() {
        let html = "<html><body><p>text</p></body></html>";
        let error = extract(html, Some("#missing")).unwrap_err();
        assert!(matches!(error, ExtractError::SelectorNotFound));
    }
}
