mod diff;
mod extract;

use std::env;
use std::net::{IpAddr, Ipv4Addr, Ipv6Addr, SocketAddr};
use std::path::PathBuf;
use std::sync::{Arc, Mutex};
use std::time::Duration;

use axum::extract::DefaultBodyLimit;
use axum::extract::State;
use axum::http::StatusCode;
use axum::response::{IntoResponse, Response};
use axum::routing::{get, post};
use axum::{Json, Router};
use chromiumoxide::BrowserConfig;
use chromiumoxide::cdp::browser_protocol::browser::BrowserContextId;
use chromiumoxide::cdp::browser_protocol::fetch::{
    ContinueRequestParams, EventRequestPaused, FailRequestParams,
};
use chromiumoxide::cdp::browser_protocol::network::ErrorReason;
use chromiumoxide::cdp::browser_protocol::target::{
    CreateBrowserContextParams, CreateTargetParams,
};
use chromiumoxide::listeners::EventStream;
use futures::StreamExt;
use regex::Regex;
use serde::{Deserialize, Serialize};
use serde_json::json;
use tokio::net::{TcpListener, lookup_host};
use tokio::sync::Mutex as AsyncMutex;
use tokio::task::JoinHandle;
use tokio::time::{self, sleep};
use tracing::{info, warn};
use url::Url;

struct SharedBrowser {
    browser: Arc<chromiumoxide::Browser>,
    handler_task: JoinHandle<()>,
}

struct AppState {
    chrome_executable: Option<PathBuf>,
    timeout: Duration,
    selector_timeout: Duration,
    settle_delay: Duration,
    allow_private_networks: bool,
    browser: AsyncMutex<Option<SharedBrowser>>,
}

const MAX_WAIT_AFTER_LOAD_MS: u64 = 15_000;
const MAX_SCROLL_STEPS: u32 = 50;

#[derive(Debug, Deserialize)]
struct CheckRequest {
    url: String,
    selector: Option<String>,
    #[serde(default)]
    ignore_patterns: Vec<String>,
    previous_content: Option<String>,
    #[serde(default)]
    wait_for_selector: Option<String>,
    #[serde(default)]
    wait_after_load_ms: u64,
    #[serde(default)]
    scroll_page: bool,
}

struct RenderOptions<'a> {
    selector: Option<&'a str>,
    wait_for_selector: Option<&'a str>,
    wait_after_load_ms: Duration,
    scroll_page: bool,
}

#[derive(Debug, Serialize)]
struct CheckResponse {
    final_url: String,
    title: String,
    content: String,
    content_hash: String,
    changed: bool,
    diff: Option<String>,
}

#[derive(Debug, Serialize)]
struct ErrorBody {
    code: &'static str,
    message: String,
}

#[derive(Debug)]
struct ApiError {
    status: StatusCode,
    code: &'static str,
    message: String,
}

impl ApiError {
    fn new(status: StatusCode, code: &'static str, message: impl Into<String>) -> Self {
        Self {
            status,
            code,
            message: message.into(),
        }
    }
}

impl IntoResponse for ApiError {
    fn into_response(self) -> Response {
        (
            self.status,
            Json(json!({ "error": ErrorBody { code: self.code, message: self.message } })),
        )
            .into_response()
    }
}

async fn health() -> Json<serde_json::Value> {
    Json(json!({ "ok": true }))
}

fn ipv4_is_blocked(ip: Ipv4Addr) -> bool {
    let octets = ip.octets();
    ip.is_loopback()
        || ip.is_private()
        || ip.is_link_local()
        || ip.is_unspecified()
        || ip.is_multicast()
        || ip.is_broadcast()
        || ip.is_documentation()
        || octets[0] == 0
        || (octets[0] == 100 && (64..=127).contains(&octets[1]))
        || (octets[0] == 198 && (18..=19).contains(&octets[1]))
        || octets[0] >= 240
}

fn ipv6_is_blocked(ip: Ipv6Addr) -> bool {
    if let Some(mapped) = ip.to_ipv4_mapped() {
        return ipv4_is_blocked(mapped);
    }
    ip.is_loopback()
        || ip.is_unspecified()
        || ip.is_multicast()
        || ip.is_unique_local()
        || ip.is_unicast_link_local()
        || (ip.segments()[0] == 0x2001 && ip.segments()[1] == 0xdb8)
}

fn ip_is_blocked(ip: IpAddr) -> bool {
    match ip {
        IpAddr::V4(v4) => ipv4_is_blocked(v4),
        IpAddr::V6(v6) => ipv6_is_blocked(v6),
    }
}

async fn ensure_allowed_url(
    url: &Url,
    allow_private_networks: bool,
    error_code: &'static str,
) -> Result<(), ApiError> {
    if allow_private_networks {
        return Ok(());
    }

    let host = url.host().ok_or_else(|| {
        ApiError::new(
            StatusCode::UNPROCESSABLE_ENTITY,
            "invalid_url",
            "URL has no host",
        )
    })?;
    let port = url.port_or_known_default().ok_or_else(|| {
        ApiError::new(
            StatusCode::UNPROCESSABLE_ENTITY,
            "invalid_url",
            "URL has no port",
        )
    })?;

    let addresses = match host {
        url::Host::Ipv4(ip) => vec![IpAddr::V4(ip)],
        url::Host::Ipv6(ip) => vec![IpAddr::V6(ip)],
        url::Host::Domain(domain) => {
            let resolved = lookup_host((domain, port)).await.map_err(|err| {
                ApiError::new(
                    StatusCode::UNPROCESSABLE_ENTITY,
                    "dns_resolution_failed",
                    format!("Could not resolve host '{domain}': {err}"),
                )
            })?;
            resolved.map(|address| address.ip()).collect()
        }
    };

    if addresses.is_empty() {
        return Err(ApiError::new(
            StatusCode::UNPROCESSABLE_ENTITY,
            "dns_resolution_failed",
            "Host did not resolve to any address",
        ));
    }

    if let Some(blocked) = addresses.iter().find(|ip| ip_is_blocked(**ip)) {
        return Err(ApiError::new(
            StatusCode::UNPROCESSABLE_ENTITY,
            error_code,
            format!("Access to non-public address {blocked} is not allowed"),
        ));
    }
    Ok(())
}

fn apply_ignore_patterns(content: &str, patterns: &[String]) -> Result<String, ApiError> {
    if patterns.is_empty() {
        return Ok(content.to_string());
    }
    let mut compiled = Vec::with_capacity(patterns.len());
    for pattern in patterns {
        let regex = Regex::new(pattern).map_err(|err| {
            ApiError::new(
                StatusCode::UNPROCESSABLE_ENTITY,
                "invalid_ignore_pattern",
                format!("Invalid ignore pattern '{pattern}': {err}"),
            )
        })?;
        compiled.push(regex);
    }
    let kept: Vec<&str> = content
        .lines()
        .filter(|line| !compiled.iter().any(|regex| regex.is_match(line)))
        .collect();
    Ok(kept.join("\n"))
}

async fn wait_for_selector(
    page: &chromiumoxide::Page,
    selector: &str,
    timeout: Duration,
) -> Result<(), ApiError> {
    let deadline = time::Instant::now() + timeout;
    loop {
        match page.find_element(selector).await {
            Ok(_) => return Ok(()),
            Err(_) if time::Instant::now() < deadline => {
                sleep(Duration::from_millis(250)).await;
            }
            Err(err) => {
                return Err(ApiError::new(
                    StatusCode::UNPROCESSABLE_ENTITY,
                    "selector_not_found",
                    format!("Selector '{selector}' was not found: {err}"),
                ));
            }
        }
    }
}

type BlockedRequest = Arc<Mutex<Option<(&'static str, String)>>>;

fn build_browser_config(state: &AppState) -> Result<BrowserConfig, ApiError> {
    let mut builder = BrowserConfig::builder()
        .no_sandbox()
        .window_size(1280, 900)
        .launch_timeout(Duration::from_secs(20))
        .request_timeout(Duration::from_secs(30))
        .arg("--disable-dev-shm-usage")
        .arg("--disable-gpu")
        .arg("--user-agent=Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36")
        .enable_request_intercept();
    if let Some(executable) = &state.chrome_executable {
        builder = builder.chrome_executable(executable);
    }
    builder
        .build()
        .map_err(|err| ApiError::new(StatusCode::INTERNAL_SERVER_ERROR, "browser_config", err))
}

fn spawn_request_interceptor(
    page: Arc<chromiumoxide::Page>,
    mut request_paused: EventStream<EventRequestPaused>,
    blocked: BlockedRequest,
    allow_private_networks: bool,
) -> JoinHandle<()> {
    tokio::spawn(async move {
        while let Some(event) = request_paused.next().await {
            let verdict = match Url::parse(&event.request.url) {
                Ok(parsed) if parsed.scheme() == "http" || parsed.scheme() == "https" => {
                    ensure_allowed_url(&parsed, allow_private_networks, "blocked_request").await
                }
                // Non-network schemes such as about:, data: and blob: are local to
                // the browser and cannot reach internal services.
                Ok(_) => Ok(()),
                Err(_) => Err(ApiError::new(
                    StatusCode::UNPROCESSABLE_ENTITY,
                    "invalid_url",
                    "Blocked a request with an invalid URL",
                )),
            };

            match verdict {
                Ok(()) => {
                    if let Err(err) = page
                        .execute(ContinueRequestParams::new(event.request_id.clone()))
                        .await
                    {
                        tracing::debug!(%err, "failed to continue intercepted request");
                    }
                }
                Err(err) => {
                    if let Ok(mut slot) = blocked.lock()
                        && slot.is_none()
                    {
                        *slot = Some((err.code, err.message));
                    }
                    if let Err(fail_err) = page
                        .execute(FailRequestParams::new(
                            event.request_id.clone(),
                            ErrorReason::BlockedByClient,
                        ))
                        .await
                    {
                        tracing::debug!(%fail_err, "failed to block intercepted request");
                    }
                }
            }
        }
    })
}

fn validate_wait_after_load_ms(value: u64) -> Result<Duration, ApiError> {
    if value > MAX_WAIT_AFTER_LOAD_MS {
        return Err(ApiError::new(
            StatusCode::UNPROCESSABLE_ENTITY,
            "invalid_wait",
            format!("wait_after_load_ms must not exceed {MAX_WAIT_AFTER_LOAD_MS} ms"),
        ));
    }
    Ok(Duration::from_millis(value))
}

fn scroll_script() -> String {
    format!(
        r"
        (async () => {{
            const step = Math.max(window.innerHeight || 600, 200);
            let y = 0;
            for (let i = 0; i < {MAX_SCROLL_STEPS}; i += 1) {{
                const height = document.body ? document.body.scrollHeight : 0;
                y = Math.min(y + step, height);
                window.scrollTo(0, y);
                await new Promise((resolve) => setTimeout(resolve, 150));
                if (y >= height) {{
                    break;
                }}
            }}
            window.scrollTo(0, 0);
            return y;
        }})()
        "
    )
}

async fn scroll_to_bottom(page: &chromiumoxide::Page) -> Result<(), ApiError> {
    page.evaluate(scroll_script()).await.map_err(|err| {
        ApiError::new(
            StatusCode::BAD_GATEWAY,
            "scroll_failed",
            format!("Could not scroll page: {err}"),
        )
    })?;
    Ok(())
}

async fn navigate_and_capture(
    page: &chromiumoxide::Page,
    state: &AppState,
    url: &str,
    options: &RenderOptions<'_>,
    blocked: &BlockedRequest,
) -> Result<(String, String), ApiError> {
    if let Err(err) = page.goto(url.to_string()).await {
        let blocked_error = blocked.lock().ok().and_then(|slot| {
            slot.as_ref().map(|(code, message)| {
                ApiError::new(StatusCode::UNPROCESSABLE_ENTITY, code, message.clone())
            })
        });
        return Err(blocked_error.unwrap_or_else(|| {
            ApiError::new(
                StatusCode::BAD_GATEWAY,
                "navigation_failed",
                format!("Failed to load page: {err}"),
            )
        }));
    }

    if let Some(wait_selector) = options.wait_for_selector {
        wait_for_selector(page, wait_selector, state.selector_timeout).await?;
    }

    if let Some(selector) = options.selector {
        wait_for_selector(page, selector, state.selector_timeout).await?;
    }

    if options.scroll_page {
        scroll_to_bottom(page).await?;
    }

    // Give client-side scripts a brief moment to finish rendering, then apply
    // any per-page extra delay requested by the user.
    sleep(state.settle_delay + options.wait_after_load_ms).await;

    let html = page.content().await.map_err(|err| {
        ApiError::new(
            StatusCode::BAD_GATEWAY,
            "content_failed",
            format!("Could not read rendered HTML: {err}"),
        )
    })?;
    let final_url = page
        .url()
        .await
        .ok()
        .flatten()
        .unwrap_or_else(|| url.to_string());
    if let Ok(parsed_final) = Url::parse(&final_url) {
        ensure_allowed_url(
            &parsed_final,
            state.allow_private_networks,
            "blocked_redirect",
        )
        .await?;
    }
    Ok((html, final_url))
}

async fn launch_browser(state: &AppState) -> Result<SharedBrowser, ApiError> {
    let config = build_browser_config(state)?;
    let (browser, mut handler) = chromiumoxide::Browser::launch(config)
        .await
        .map_err(|err| {
            ApiError::new(
                StatusCode::BAD_GATEWAY,
                "browser_launch_failed",
                format!("Could not launch headless browser: {err}"),
            )
        })?;

    let handler_task = tokio::spawn(async move {
        while let Some(event) = handler.next().await {
            if let Err(err) = event {
                tracing::debug!(%err, "browser handler event error");
            }
        }
    });
    Ok(SharedBrowser {
        browser: Arc::new(browser),
        handler_task,
    })
}

struct BrowserPage {
    page: chromiumoxide::Page,
    browser: Arc<chromiumoxide::Browser>,
    context_id: BrowserContextId,
}

impl BrowserPage {
    async fn close(self) {
        let _ = self.page.close().await;
        let _ = self.browser.dispose_browser_context(self.context_id).await;
    }
}

async fn create_isolated_page(
    browser: &Arc<chromiumoxide::Browser>,
) -> Result<BrowserPage, ApiError> {
    let context_id = browser
        .create_browser_context(CreateBrowserContextParams::default())
        .await
        .map_err(|err| {
            ApiError::new(
                StatusCode::BAD_GATEWAY,
                "browser_context_failed",
                format!("Could not create browser context: {err}"),
            )
        })?;
    let params = CreateTargetParams {
        url: "about:blank".to_string(),
        browser_context_id: Some(context_id.clone()),
        ..Default::default()
    };
    match browser.new_page(params).await {
        Ok(page) => Ok(BrowserPage {
            page,
            browser: Arc::clone(browser),
            context_id,
        }),
        Err(err) => {
            let _ = browser.dispose_browser_context(context_id).await;
            Err(ApiError::new(
                StatusCode::BAD_GATEWAY,
                "browser_page_failed",
                format!("Could not open browser page: {err}"),
            ))
        }
    }
}

async fn open_browser_page(state: &AppState) -> Result<BrowserPage, ApiError> {
    let browser = {
        let mut guard = state.browser.lock().await;
        let healthy = matches!(
            guard.as_ref(),
            Some(shared) if !shared.handler_task.is_finished()
        );
        if !healthy {
            if let Some(mut broken) = guard.take() {
                broken.handler_task.abort();
                if let Some(browser) = Arc::get_mut(&mut broken.browser) {
                    let _ = browser.close().await;
                }
            }
            let shared = launch_browser(state).await?;
            *guard = Some(shared);
        }
        Arc::clone(
            &guard
                .as_ref()
                .ok_or_else(|| {
                    ApiError::new(
                        StatusCode::BAD_GATEWAY,
                        "browser_unavailable",
                        "Browser is not available",
                    )
                })?
                .browser,
        )
    };
    create_isolated_page(&browser).await
}

async fn render_page(
    state: &AppState,
    url: &str,
    options: &RenderOptions<'_>,
) -> Result<(String, String), ApiError> {
    let browser_page = open_browser_page(state).await?;
    let page = Arc::new(browser_page.page.clone());

    let request_paused = page
        .event_listener::<EventRequestPaused>()
        .await
        .map_err(|err| {
            ApiError::new(
                StatusCode::BAD_GATEWAY,
                "request_interception_failed",
                format!("Could not enable request interception: {err}"),
            )
        })?;
    let blocked: BlockedRequest = Arc::new(Mutex::new(None));
    let intercept_task = spawn_request_interceptor(
        Arc::clone(&page),
        request_paused,
        Arc::clone(&blocked),
        state.allow_private_networks,
    );

    let outcome = navigate_and_capture(&page, state, url, options, &blocked).await;

    intercept_task.abort();
    browser_page.close().await;
    outcome
}

async fn check(
    State(state): State<Arc<AppState>>,
    Json(request): Json<CheckRequest>,
) -> Result<Json<CheckResponse>, ApiError> {
    let url = request.url.trim();
    let parsed = Url::parse(url).map_err(|_| {
        ApiError::new(
            StatusCode::UNPROCESSABLE_ENTITY,
            "invalid_url",
            "Invalid URL",
        )
    })?;
    if parsed.scheme() != "http" && parsed.scheme() != "https" {
        return Err(ApiError::new(
            StatusCode::UNPROCESSABLE_ENTITY,
            "invalid_url",
            "Only http and https URLs are supported",
        ));
    }

    ensure_allowed_url(&parsed, state.allow_private_networks, "blocked_url").await?;

    let selector = request
        .selector
        .as_deref()
        .map(str::trim)
        .filter(|value| !value.is_empty());
    let wait_for_selector = request
        .wait_for_selector
        .as_deref()
        .map(str::trim)
        .filter(|value| !value.is_empty());
    let wait_after_load_ms = validate_wait_after_load_ms(request.wait_after_load_ms)?;
    let ignore_patterns = request
        .ignore_patterns
        .iter()
        .map(|pattern| pattern.trim().to_string())
        .filter(|pattern| !pattern.is_empty())
        .collect::<Vec<_>>();

    let options = RenderOptions {
        selector,
        wait_for_selector,
        wait_after_load_ms,
        scroll_page: request.scroll_page,
    };
    let (html, final_url) = time::timeout(state.timeout, render_page(&state, url, &options))
        .await
        .map_err(|_| {
            ApiError::new(
                StatusCode::GATEWAY_TIMEOUT,
                "timeout",
                "Page rendering timed out",
            )
        })??;

    let extracted = extract::extract(&html, selector).map_err(|err| {
        ApiError::new(
            StatusCode::UNPROCESSABLE_ENTITY,
            "extraction_failed",
            err.to_string(),
        )
    })?;

    let filtered = apply_ignore_patterns(&extracted.text, &ignore_patterns)?;
    if filtered.trim().is_empty() {
        return Err(ApiError::new(
            StatusCode::UNPROCESSABLE_ENTITY,
            "empty_content_after_ignore",
            "Page content is empty after applying ignore patterns",
        ));
    }
    let content = diff::limit_content(&filtered);
    let content_hash = diff::content_hash(&content);

    let (changed, diff_text) = match request.previous_content.as_deref() {
        None => (false, None),
        Some(previous) if previous == content => (false, None),
        Some(previous) => (true, Some(diff::unified_diff(previous, &content))),
    };

    info!(
        url = %final_url,
        selector = ?selector,
        changed,
        content_chars = content.chars().count(),
        "scraped page"
    );

    Ok(Json(CheckResponse {
        final_url,
        title: extracted.title,
        content,
        content_hash,
        changed,
        diff: diff_text,
    }))
}

#[tokio::main]
async fn main() {
    tracing_subscriber::fmt()
        .with_env_filter(
            tracing_subscriber::EnvFilter::try_from_default_env()
                .unwrap_or_else(|_| tracing_subscriber::EnvFilter::new("info")),
        )
        .init();

    let chrome_executable = env::var("CHROME_PATH")
        .ok()
        .filter(|value| !value.is_empty())
        .map(PathBuf::from);
    if let Some(path) = &chrome_executable {
        info!(path = %path.display(), "using explicit Chromium executable");
    }

    let allow_private_networks = matches!(
        env::var("SCRAPER_ALLOW_PRIVATE_NETWORKS")
            .unwrap_or_default()
            .to_ascii_lowercase()
            .as_str(),
        "1" | "true" | "yes"
    );
    if allow_private_networks {
        warn!("private network scraping is enabled; use this for local testing only");
    }

    let state = Arc::new(AppState {
        chrome_executable,
        timeout: Duration::from_secs(60),
        selector_timeout: Duration::from_secs(8),
        settle_delay: Duration::from_millis(600),
        allow_private_networks,
        browser: AsyncMutex::new(None),
    });

    let app = Router::new()
        .route("/health", get(health))
        .route("/check", post(check))
        .layer(DefaultBodyLimit::max(10 * 1024 * 1024))
        .with_state(state);

    let port: u16 = env::var("SCRAPER_PORT")
        .ok()
        .and_then(|value| value.parse().ok())
        .unwrap_or(8001);
    let addr = SocketAddr::from(([0, 0, 0, 0], port));
    let listener = TcpListener::bind(addr)
        .await
        .expect("failed to bind scraper port");
    info!(%addr, "diffmind-scraper listening");
    if let Err(err) = axum::serve(listener, app).await {
        warn!(%err, "scraper server stopped");
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn blocks_private_and_metadata_addresses() {
        for ip in [
            "127.0.0.1",
            "10.0.0.1",
            "192.168.1.1",
            "172.16.0.1",
            "169.254.169.254",
            "100.64.0.1",
            "0.0.0.0",
            "::1",
            "fc00::1",
            "fe80::1",
            "::ffff:127.0.0.1",
        ] {
            assert!(ip_is_blocked(ip.parse().unwrap()), "{ip} must be blocked");
        }
    }

    #[test]
    fn allows_public_addresses() {
        for ip in ["8.8.8.8", "1.1.1.1", "2606:4700:4700::1111"] {
            assert!(!ip_is_blocked(ip.parse().unwrap()), "{ip} must be allowed");
        }
    }

    #[test]
    fn filters_ignored_lines() {
        let content = "Price: 100\nUpdated: 2026-12-17\nIn stock";
        let filtered = apply_ignore_patterns(
            content,
            &["^Updated:".to_string(), r"\d{4}-\d{2}-\d{2}".to_string()],
        )
        .unwrap();
        assert_eq!(filtered, "Price: 100\nIn stock");
    }

    #[test]
    fn validates_wait_after_load() {
        assert_eq!(
            validate_wait_after_load_ms(0).unwrap(),
            Duration::from_millis(0)
        );
        assert_eq!(
            validate_wait_after_load_ms(MAX_WAIT_AFTER_LOAD_MS)
                .unwrap()
                .as_millis(),
            u128::from(MAX_WAIT_AFTER_LOAD_MS)
        );
        let error = validate_wait_after_load_ms(MAX_WAIT_AFTER_LOAD_MS + 1).unwrap_err();
        assert_eq!(error.code, "invalid_wait");
    }

    #[test]
    fn rejects_invalid_ignore_pattern() {
        let error = apply_ignore_patterns("content", &["[".to_string()]).unwrap_err();
        assert_eq!(error.code, "invalid_ignore_pattern");
    }
}
