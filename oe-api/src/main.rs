#[global_allocator]
static GLOBAL: mimalloc::MiMalloc = mimalloc::MiMalloc;

use std::env;
use std::net::SocketAddr;
use std::process::ExitCode;
use std::sync::Arc;
use std::time::Duration;

use oe_api::config::Config;
use oe_api::db::Db;
use oe_api::routes::{build_router, AppState};
use oe_api::sync::{SyncController, SystemClock};
use tracing_subscriber::EnvFilter;

fn main() -> ExitCode {
    let args: Vec<String> = env::args().collect();
    let subcommand = args.get(1).map(String::as_str).unwrap_or("serve");

    match subcommand {
        "healthcheck" => run_healthcheck(),
        "serve" => run_server(),
        "-h" | "--help" | "help" => {
            println!("Usage: oe-api [serve|healthcheck]");
            ExitCode::SUCCESS
        }
        other => {
            eprintln!("Unknown subcommand '{other}'. Usage: oe-api [serve|healthcheck]");
            ExitCode::from(2)
        }
    }
}

fn load_config() -> Result<Config, String> {
    let skip_dotenv = env::var("OE_NO_DOTENV")
        .map(|v| matches!(v.trim().to_ascii_lowercase().as_str(), "1" | "true" | "yes"))
        .unwrap_or(false);
    if skip_dotenv {
        Config::from_env()
    } else {
        Config::from_dotenv_and_env()
    }
}

fn run_healthcheck() -> ExitCode {
    let port: u16 = env::var("OE_PORT")
        .ok()
        .and_then(|v| v.trim().parse::<u16>().ok())
        .unwrap_or(8080);

    let rt = match tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
    {
        Ok(rt) => rt,
        Err(err) => {
            eprintln!("healthcheck runtime error: {err}");
            return ExitCode::FAILURE;
        }
    };

    rt.block_on(async move {
        let client = match reqwest::Client::builder()
            .no_proxy()
            .timeout(Duration::from_secs(3))
            .build()
        {
            Ok(c) => c,
            Err(err) => {
                eprintln!("healthcheck client build failed: {err}");
                return ExitCode::FAILURE;
            }
        };

        let url = format!("http://127.0.0.1:{port}/health");
        match client.get(&url).send().await {
            Ok(resp) if resp.status().is_success() => {
                match resp.json::<serde_json::Value>().await {
                    Ok(body) if body.get("status").and_then(|v| v.as_str()).is_some() => {
                        ExitCode::SUCCESS
                    }
                    Ok(_) => {
                        eprintln!("healthcheck received unexpected payload from {url}");
                        ExitCode::FAILURE
                    }
                    Err(err) => {
                        eprintln!("healthcheck JSON parse error from {url}: {err}");
                        ExitCode::FAILURE
                    }
                }
            }
            Ok(resp) => {
                eprintln!("healthcheck HTTP {} from {url}", resp.status());
                ExitCode::FAILURE
            }
            Err(err) => {
                eprintln!("healthcheck request to {url} failed: {err}");
                ExitCode::FAILURE
            }
        }
    })
}

fn run_server() -> ExitCode {
    let env_filter = EnvFilter::try_from_default_env()
        .unwrap_or_else(|_| EnvFilter::new("oe_api=info,tower_http=info"));
    tracing_subscriber::fmt().with_env_filter(env_filter).init();

    let config = match load_config() {
        Ok(cfg) => Arc::new(cfg),
        Err(err) => {
            tracing::error!(error = %err, "failed to load configuration");
            return ExitCode::FAILURE;
        }
    };

    let rt = match tokio::runtime::Builder::new_multi_thread()
        .worker_threads(2)
        .max_blocking_threads(4)
        .enable_all()
        .build()
    {
        Ok(rt) => rt,
        Err(err) => {
            tracing::error!(error = %err, "failed to build Tokio runtime");
            return ExitCode::FAILURE;
        }
    };

    rt.block_on(async move {
        let db = match Db::open(&config).await {
            Ok(db) => db,
            Err(err) => {
                tracing::error!(error = %err, "failed to open SQLite WAL database");
                return ExitCode::FAILURE;
            }
        };

        let clock = Arc::new(SystemClock);
        let sync = match SyncController::new(Arc::clone(&config), db.clone(), clock) {
            Ok(ctrl) => Arc::new(ctrl),
            Err(err) => {
                tracing::error!(error = %err, "failed to initialize SyncController");
                return ExitCode::FAILURE;
            }
        };

        let bg_handle = Arc::clone(&sync).spawn_background_loop();

        let bind_addr: SocketAddr = match format!("{}:{}", config.host, config.port).parse() {
            Ok(addr) => addr,
            Err(err) => {
                tracing::error!(error = %err, host = %config.host, port = config.port, "invalid bind address");
                bg_handle.abort();
                return ExitCode::FAILURE;
            }
        };

        let listener = match tokio::net::TcpListener::bind(bind_addr).await {
            Ok(l) => l,
            Err(err) => {
                tracing::error!(error = %err, %bind_addr, "failed to bind TCP listener");
                bg_handle.abort();
                return ExitCode::FAILURE;
            }
        };

        let state = AppState {
            config: Arc::clone(&config),
            db: db.clone(),
            sync,
        };
        let app = build_router(state);

        tracing::info!(
            %bind_addr,
            sync_mode = config.sync_mode_label(),
            sync_years = %config.sync_years,
            ready = db.is_ready(),
            "oe-api listening"
        );

        let server_res = axum::serve(listener, app)
            .with_graceful_shutdown(shutdown_signal())
            .await;

        bg_handle.abort();
        if let Err(err) = db.checkpoint_and_shrink().await {
            tracing::warn!(error = %err, "shutdown wal_checkpoint encountered an error");
        }

        match server_res {
            Ok(()) => {
                tracing::info!("oe-api shut down cleanly");
                ExitCode::SUCCESS
            }
            Err(err) => {
                tracing::error!(error = %err, "axum server exited with error");
                ExitCode::FAILURE
            }
        }
    })
}

async fn shutdown_signal() {
    let ctrl_c = async {
        let _ = tokio::signal::ctrl_c().await;
    };

    #[cfg(unix)]
    let terminate = async {
        use tokio::signal::unix::{signal, SignalKind};
        if let Ok(mut sig) = signal(SignalKind::terminate()) {
            sig.recv().await;
        }
    };

    #[cfg(not(unix))]
    let terminate = std::future::pending::<()>();

    tokio::select! {
        _ = ctrl_c => {},
        _ = terminate => {},
    }
    tracing::info!("shutdown signal received");
}
