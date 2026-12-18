pub mod archive;
pub mod frontier;
pub mod federation;
pub mod identity;
pub mod advertisement;
pub mod peer_registry;
pub mod directory_client;
pub mod peer_auth;
pub mod peer_search;
pub mod peer_transport;
pub mod fetch;
pub mod robots;
pub mod crawler;
pub mod url_safety;
pub mod host_rank;
pub mod common_crawl;
pub mod snapshot_storage;
pub mod snapshot;

use anyhow::{Context, Result, anyhow};
use axum::{
    Json, Router,
    extract::{DefaultBodyLimit, Query, State},
    http::StatusCode,
    response::IntoResponse,
    routing::{get, post},
};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::{
    env,
    fs::{self, File},
    io::{self, BufRead, BufReader, Read, Seek, SeekFrom, Write},
    net::SocketAddr,
    path::{Path, PathBuf},
    sync::Arc,
};
use tokio::sync::{OwnedSemaphorePermit, Semaphore};
use tantivy::{
    Index, IndexReader, IndexWriter, TantivyDocument, Term,
    collector::TopDocs,
    query::QueryParser,
    schema::{Field, Schema, STORED, TEXT, STRING, Value},
};
use tokio::net::TcpListener;
use tracing::{info, warn};
use url::Url;

const DEFAULT_DATA_DIR: &str = "./mobster-search-data";

/// Decide whether startup may create a new identity when the local key is absent.
/// Persistent deployments opt in with MOBSTER_REQUIRE_PERSISTENT_IDENTITY=true;
/// local development keeps the historical create-on-first-run behavior.
fn snapshot_restore_node_id(
    identity_exists: bool,
    configured_node_id: Option<&str>,
    require_persistent_identity: bool,
) -> Result<Option<String>> {
    let configured_node_id = configured_node_id.map(str::trim).filter(|value| !value.is_empty());
    if !identity_exists && require_persistent_identity && configured_node_id.is_none() {
        return Err(anyhow!(
            "persistent node identity is required, but node-ed25519.key is missing and MOBSTER_SNAPSHOT_RESTORE_NODE_ID is not configured; refusing to generate a replacement identity"
        ));
    }
    Ok(configured_node_id.map(str::to_owned))
}

fn persistent_identity_required() -> Result<bool> {
    match env::var("MOBSTER_REQUIRE_PERSISTENT_IDENTITY") {
        Ok(value) if value.trim().eq_ignore_ascii_case("true") => Ok(true),
        Ok(value) if value.trim().eq_ignore_ascii_case("false") || value.trim().is_empty() => Ok(false),
        Ok(_) => Err(anyhow!(
            "MOBSTER_REQUIRE_PERSISTENT_IDENTITY must be either true or false"
        )),
        Err(env::VarError::NotPresent) => Ok(false),
        Err(error) => Err(error).context("read MOBSTER_REQUIRE_PERSISTENT_IDENTITY"),
    }
}

/// True for HTML media types, including XHTML served as XML.
pub fn is_html_content_type(value: &str) -> bool {
    let media_type = value.split(';').next().unwrap_or("").trim();
    media_type.eq_ignore_ascii_case("text/html")
        || media_type.eq_ignore_ascii_case("application/xhtml+xml")
}

/// True for syntactically valid XML media types, including structured syntax suffixes.
pub fn is_xml_content_type(value: &str) -> bool {
    let media_type = value.split(';').next().unwrap_or("").trim();
    if media_type.eq_ignore_ascii_case("application/xml")
        || media_type.eq_ignore_ascii_case("text/xml")
    {
        return true;
    }
    let Some((type_name, subtype)) = media_type.split_once('/') else {
        return false;
    };
    let is_token = |part: &str| {
        !part.is_empty()
            && part.bytes().all(|byte| {
                byte.is_ascii_alphanumeric()
                    || b"!#$%&'*+-.^_|~".contains(&byte)
                    || byte == 0x60
            })
    };
    is_token(type_name)
        && is_token(subtype)
        && subtype.len() > "+xml".len()
        && subtype.to_ascii_lowercase().ends_with("+xml")
}

/// True only for the text/plain media type, optionally followed by parameters.
fn is_plain_text_content_type(value: &str) -> bool {
    value.split(';').next().unwrap_or("").trim().eq_ignore_ascii_case("text/plain")
}

/// Content-Type is a singleton field. Reject missing or duplicate instances
/// rather than silently trusting whichever value happens to appear first.
pub fn unique_content_type(headers: &[(String, String)]) -> Option<String> {
    let mut values = headers.iter()
        .filter(|(name, _)| name.eq_ignore_ascii_case("content-type"));
    let value = values.next()?.1.trim();
    if values.next().is_some() || value.is_empty() {
        return None;
    }
    Some(value.to_owned())
}

/// Archived bodies are decoded as-is, so every Content-Encoding token must
/// explicitly be identity. Missing encoding means identity per HTTP semantics.
pub fn content_encoding_is_identity(headers: &[(String, String)]) -> bool {
    headers.iter()
        .filter(|(name, _)| name.eq_ignore_ascii_case("content-encoding"))
        .all(|(_, value)| {
            let value = value.trim();
            !value.is_empty()
                && value.split(',').all(|coding| coding.trim().eq_ignore_ascii_case("identity"))
        })
}

const MAX_QUERY_CHARS: usize = 512;
const MAX_URL_BYTES: usize = 2_048;
const MAX_TITLE_BYTES: usize = 512;
const MAX_DESCRIPTION_BYTES: usize = 4_096;
const MAX_VIDEO_OBJECTS_PER_PAGE: usize = 20;
const MAX_BODY_BYTES: usize = 1_048_576;
const MAX_SNIPPET_SOURCE_BYTES: usize = 8 * 1_024;
// Allows worst-case JSON escaping overhead while preventing unbounded line allocation.
const MAX_JSONL_LINE_BYTES: usize = 8 * 1_048_576;
const MAX_PAGE: usize = 100;
const DEFAULT_PAGE_SIZE: usize = 10;
const MAX_PAGE_SIZE: usize = 20;

#[derive(Clone)]
struct Fields {
    title: Field,
    url: Field,
    source_url: Field,
    host: Field,
    body: Field,
    snippet: Field,
    content_type: Field,
    video_description: Field,
    thumbnail_url: Field,
    duration: Field,
    published_at: Field,
    content_hash: Field,
    fetched_at: Field,
}

struct IndexSnapshot {
    index: Index,
    reader: IndexReader,
    generation: String,
}

struct AppState {
    index_state: std::sync::RwLock<IndexSnapshot>,
    fields: Fields,
    data_dir: PathBuf,
    query_slots: Arc<Semaphore>,
    node_identity: Arc<identity::NodeIdentity>,
    peer_challenge_slots: Arc<Semaphore>,
    peer_search_slots: Arc<Semaphore>,
    peer_registry: Arc<tokio::sync::Mutex<peer_registry::PeerRegistryStore>>,
    peer_search_nonces: Arc<tokio::sync::Mutex<std::collections::HashMap<String, i64>>>,
    peer_request_rates: Arc<tokio::sync::Mutex<std::collections::HashMap<String, std::collections::VecDeque<i64>>>>,
}

#[derive(Debug, Deserialize)]
struct IngestDocument {
    url: String,
    title: String,
    #[serde(default)]
    body: String,
    #[serde(default)]
    description: String,
    #[serde(default)]
    content_type: String,
    #[serde(default)]
    fetched_at: u64,
}

#[derive(Debug, Deserialize)]
struct SearchParams {
    q: String,
    #[serde(default)]
    page: usize,
    #[serde(default)]
    limit: Option<usize>,
    #[serde(default)]
    kind: Option<String>,
}

#[derive(Debug, Serialize)]
struct SearchResponse {
    query: String,
    page: usize,
    has_more: bool,
    results: Vec<SearchHit>,
}

#[derive(Debug, Clone, Serialize)]
struct AlternateSource {
    title: String,
    url: String,
    domain: String,
}

#[derive(Debug, Serialize)]
struct SearchHit {
    title: String,
    url: String,
    domain: String,
    snippet: String,
    content_type: String,
    video_description: Option<String>,
    thumbnail_url: Option<String>,
    duration: Option<String>,
    published_at: Option<String>,
    /// Other independently indexed URLs carrying substantially the same page.
    /// Additive API field: older clients can ignore it safely.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    alternate_sources: Vec<AlternateSource>,
    #[serde(skip)]
    content_simhash: Option<u64>,
    #[serde(skip)]
    content_fingerprint: Option<String>,
}

fn schema_and_fields() -> (Schema, Fields) {
    let mut builder = Schema::builder();
    let title = builder.add_text_field("title", TEXT | STORED);
    let url = builder.add_text_field("url", STRING | STORED);
    // The canonical/display URL may change between crawls. Keep the fetched
    // URL separately so replay can always replace every record from its source.
    let source_url = builder.add_text_field("source_url", STRING | STORED);
    let host = builder.add_text_field("host", STRING | STORED);
    let body = builder.add_text_field("body", TEXT);
    let snippet = builder.add_text_field("snippet", TEXT | STORED);
    let content_type = builder.add_text_field("content_type", STRING | STORED);
    let video_description = builder.add_text_field("video_description", STORED);
    let thumbnail_url = builder.add_text_field("thumbnail_url", STORED);
    let duration = builder.add_text_field("duration", STORED);
    let published_at = builder.add_text_field("published_at", STORED);
    let content_hash = builder.add_text_field("content_hash", STRING | STORED);
    let fetched_at = builder.add_u64_field("fetched_at", STORED);
    (
        builder.build(),
        Fields { title, url, source_url, host, body, snippet, content_type, video_description, thumbnail_url, duration, published_at, content_hash, fetched_at },
    )
}

fn index_generation_path(index_dir: &Path) -> PathBuf {
    index_dir.join("mobster.index-generation")
}

fn ensure_index_generation(index_dir: &Path, replace: bool) -> Result<String> {
    let path = index_generation_path(index_dir);
    if !replace && path.is_file() {
        let existing = fs::read_to_string(&path)
            .with_context(|| format!("read index generation {}", path.display()))?;
        let existing = existing.trim();
        if !existing.is_empty() {
            return Ok(existing.to_owned());
        }
    }

    let generation = uuid::Uuid::new_v4().to_string();
    let temporary = index_dir.join("mobster.index-generation.tmp");
    let mut file = File::create(&temporary)
        .with_context(|| format!("create index generation {}", temporary.display()))?;
    file.write_all(generation.as_bytes())?;
    file.sync_all()?;
    drop(file);
    fs::rename(&temporary, &path)
        .with_context(|| format!("publish index generation {}", path.display()))?;
    File::open(index_dir)?.sync_all()
        .with_context(|| format!("sync index directory {}", index_dir.display()))?;
    Ok(generation)
}

fn open_or_create_index_at(index_dir: &Path) -> Result<(Index, Fields)> {
    fs::create_dir_all(index_dir)
        .with_context(|| format!("create index directory {}", index_dir.display()))?;
    let (schema, fields) = schema_and_fields();
    let index_was_present = index_dir.join("meta.json").is_file();
    let index = if index_was_present {
        let index = Index::open_in_dir(index_dir).context("open existing Tantivy index")?;
        if index.schema() != schema {
            return Err(anyhow!(
                "existing Tantivy index schema does not match this search-node version; refusing to query or ingest with incompatible field IDs"
            ));
        }
        // Opening meta.json alone does not prove that the referenced segment
        // files are readable. Force Tantivy to construct a reader before this
        // index is accepted; on failure, preserve the files and require an
        // explicit WARC-backed rebuild rather than silently creating an empty index.
        let reader = index.reader().context(
            "existing Tantivy index failed reader validation; preserve it and run rebuild-index from the WARC archive"
        )?;
        let _ = reader.searcher().num_docs();
        index
    } else {
        Index::create_in_dir(index_dir, schema).context("create Tantivy index")?
    };
    // A new Tantivy index must never inherit the previous index's replay offset.
    ensure_index_generation(index_dir, !index_was_present)?;
    Ok((index, fields))
}


#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
enum RebuildActivationPhase {
    Prepared,
    PreviousMoved,
    NewActivated,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
struct RebuildActivationJournal {
    phase: RebuildActivationPhase,
    backup_name: Option<String>,
}


/// Serialize operations that replay WARC into the active index or replace it.
/// The lock is a stable sidecar, not a lock on the index directory that rebuild
/// renames. Callers open the active index only after acquiring this lock.
fn lock_index_maintenance_shared(data_dir: &Path) -> Result<File> {

    fs::create_dir_all(data_dir)
        .with_context(|| format!("create index data directory {}", data_dir.display()))?;
    let path = data_dir.join("index.maintenance.lock");
    let file = fs::OpenOptions::new()
        .create(true)
        .read(true)
        .write(true)
        .open(&path)
        .with_context(|| format!("open index maintenance lock {}", path.display()))?;
    file.lock_shared()
        .with_context(|| format!("acquire shared index maintenance lock {}", path.display()))?;
    Ok(file)
}

struct MaintenanceLockTiming {
    operation: &'static str,
    wait: std::time::Duration,
    acquired_at: std::time::Instant,
}

impl Drop for MaintenanceLockTiming {
    fn drop(&mut self) {
        tracing::debug!(
            target: "mobster::index_lock",
            operation = self.operation,
            wait_us = self.wait.as_micros() as u64,
            hold_us = self.acquired_at.elapsed().as_micros() as u64,
            "shared index maintenance lock timing"
        );
    }
}

struct ExclusiveMaintenanceLock {
    _file: File,
    wait: std::time::Duration,
    acquired_at: std::time::Instant,
}

impl Drop for ExclusiveMaintenanceLock {
    fn drop(&mut self) {
        tracing::debug!(
            target: "mobster::index_lock",
            operation = "exclusive_maintenance",
            wait_us = self.wait.as_micros() as u64,
            hold_us = self.acquired_at.elapsed().as_micros() as u64,
            "exclusive index maintenance lock timing"
        );
    }
}

fn lock_index_maintenance(data_dir: &Path) -> Result<ExclusiveMaintenanceLock> {
    use fs2::FileExt;

    fs::create_dir_all(data_dir)
        .with_context(|| format!("create index data directory {}", data_dir.display()))?;
    let path = data_dir.join("index.maintenance.lock");
    let file = fs::OpenOptions::new()
        .create(true)
        .read(true)
        .write(true)
        .open(&path)
        .with_context(|| format!("open index maintenance lock {}", path.display()))?;
    let wait_started = std::time::Instant::now();
    file.lock_exclusive()
        .with_context(|| format!("acquire index maintenance lock {}", path.display()))?;
    Ok(ExclusiveMaintenanceLock {
        _file: file,
        wait: wait_started.elapsed(),
        acquired_at: std::time::Instant::now(),
    })
}

fn rebuild_activation_journal_path(data_dir: &Path) -> PathBuf {
    data_dir.join("index.rebuild-activation.json")
}

fn write_rebuild_activation_journal(data_dir: &Path, journal: &RebuildActivationJournal) -> Result<()> {
    let path = rebuild_activation_journal_path(data_dir);
    let temporary = data_dir.join("index.rebuild-activation.json.tmp");
    let bytes = serde_json::to_vec(journal).context("serialize rebuild activation journal")?;
    let mut file = File::create(&temporary)
        .with_context(|| format!("create rebuild activation journal {}", temporary.display()))?;
    file.write_all(&bytes)?;
    file.sync_all()?;
    drop(file);
    fs::rename(&temporary, &path)
        .with_context(|| format!("publish rebuild activation journal {}", path.display()))?;
    File::open(data_dir)?.sync_all()
        .with_context(|| format!("sync rebuild journal directory {}", data_dir.display()))?;
    Ok(())
}

fn sync_rebuild_directory(data_dir: &Path) -> Result<()> {
    File::open(data_dir)?.sync_all()
        .with_context(|| format!("sync rebuild directory {}", data_dir.display()))
}

fn recover_rebuild_activation(data_dir: &Path) -> Result<()> {
    let journal_path = rebuild_activation_journal_path(data_dir);
    if !journal_path.exists() {
        return Ok(());
    }
    let bytes = fs::read(&journal_path)
        .with_context(|| format!("read rebuild activation journal {}", journal_path.display()))?;
    let mut journal: RebuildActivationJournal = serde_json::from_slice(&bytes)
        .context("rebuild activation journal is corrupt; preserve index, staging, and backup directories for manual recovery")?;

    let active = data_dir.join("index");
    let staging = data_dir.join("index.rebuild");
    let backup = match journal.backup_name.as_deref() {
        Some(name) if name.starts_with("index.backup-") && Path::new(name).file_name().and_then(|v| v.to_str()) == Some(name) => Some(data_dir.join(name)),
        Some(_) => return Err(anyhow!("rebuild activation journal contains an unsafe backup path; preserve all index directories")),
        None => None,
    };

    // The filesystem state can be one rename ahead of the journal if power
    // failed after rename+directory sync but before the next journal update.
    if active.exists() && !staging.exists() {
        journal.phase = RebuildActivationPhase::NewActivated;
    } else if !active.exists() && staging.exists() {
        if matches!(journal.phase, RebuildActivationPhase::Prepared) {
            if let Some(backup_path) = backup.as_ref() {
                if !backup_path.exists() {
                    return Err(anyhow!("rebuild recovery expected previous index backup at {}; refusing to proceed", backup_path.display()));
                }
            }
        }
        fs::rename(&staging, &active).context("recover activation of staged Tantivy index")?;
        sync_rebuild_directory(data_dir)?;
        journal.phase = RebuildActivationPhase::NewActivated;
    } else if !active.exists() && !staging.exists() {
        if let Some(backup_path) = backup.as_ref().filter(|path| path.exists()) {
            fs::rename(backup_path, &active).context("restore previous index after interrupted rebuild")?;
            sync_rebuild_directory(data_dir)?;
        } else {
            return Err(anyhow!("rebuild recovery found no active, staging, or backup index; preserve data for manual recovery"));
        }
    } else if active.exists() && staging.exists() {
        if !matches!(journal.phase, RebuildActivationPhase::Prepared) {
            return Err(anyhow!("rebuild activation journal conflicts with active and staging directories; preserve all index data for manual recovery"));
        }
        // Activation had not started. Preserve the old active index and
        // abandon the staged rebuild rather than guessing its state.
        fs::remove_dir_all(&staging).context("remove unactivated rebuild staging directory")?;
        sync_rebuild_directory(data_dir)?;
    }

    if matches!(journal.phase, RebuildActivationPhase::NewActivated) && !active.exists() {
        if let Some(backup_path) = backup.as_ref().filter(|path| path.exists()) {
            fs::rename(backup_path, &active).context("restore backup because activated index is missing")?;
            sync_rebuild_directory(data_dir)?;
        } else {
            return Err(anyhow!("activated rebuild index is missing and no backup is available"));
        }
    }
    fs::remove_file(&journal_path).context("remove completed rebuild activation journal")?;
    sync_rebuild_directory(data_dir)?;
    Ok(())
}

fn open_or_create_index(data_dir: &Path) -> Result<(Index, Fields)> {
    let _maintenance_lock = lock_index_maintenance(data_dir)?;
    open_or_create_index_under_maintenance_lock(data_dir)
}

fn open_or_create_index_under_maintenance_lock(data_dir: &Path) -> Result<(Index, Fields)> {
    recover_rebuild_activation(data_dir)?;
    open_or_create_index_at(&data_dir.join("index"))
}

fn read_index_generation(data_dir: &Path) -> Result<String> {
    let path = index_generation_path(&data_dir.join("index"));
    let generation = fs::read_to_string(&path)
        .with_context(|| format!("read active index generation {}", path.display()))?;
    let generation = generation.trim();
    if generation.is_empty() {
        return Err(anyhow!("active index generation marker is empty"));
    }
    Ok(generation.to_owned())
}

/// Reopen the active Tantivy index when a rebuild has activated a new
/// generation. The caller holds the shared maintenance lock for the complete
/// request, preventing a rebuild from swapping the directory between refresh
/// and the query that uses the selected reader.
fn refresh_index_snapshot_under_maintenance_lock(state: &AppState) -> Result<()> {
    let generation = read_index_generation(&state.data_dir)?;
    {
        let snapshot = state.index_state.read()
            .map_err(|_| anyhow!("search index state lock is poisoned"))?;
        if snapshot.generation == generation {
            return Ok(());
        }
    }

    let index_dir = state.data_dir.join("index");
    let (schema, _) = schema_and_fields();
    let index = Index::open_in_dir(&index_dir).context("open newly activated Tantivy index")?;
    if index.schema() != schema {
        return Err(anyhow!("newly activated Tantivy index schema does not match this search-node version"));
    }
    let reader = index.reader().context("open reader for newly activated Tantivy index")?;
    let _ = reader.searcher().num_docs();

    let mut snapshot = state.index_state.write()
        .map_err(|_| anyhow!("search index state lock is poisoned"))?;
    if snapshot.generation != generation {
        *snapshot = IndexSnapshot { index, reader, generation };
    }
    Ok(())
}

/// Build separately from the durable WARC archive. The active index is not
/// touched until replay succeeds. The previous index is retained as a backup.
fn rebuild_index_from_warc(data_dir: &Path, archive_path: &Path) -> Result<(usize, Option<PathBuf>)> {
    let _maintenance_lock = lock_index_maintenance(data_dir)?;
    recover_rebuild_activation(data_dir)?;
    if !archive_path.is_file() {
        return Err(anyhow!("WARC archive does not exist: {}", archive_path.display()));
    }
    fs::create_dir_all(data_dir)
        .with_context(|| format!("create data directory {}", data_dir.display()))?;
    let active = data_dir.join("index");
    let staging = data_dir.join("index.rebuild");
    if staging.exists() {
        return Err(anyhow!("staging directory already exists at {}; inspect or move it before rebuilding", staging.display()));
    }

    let (index, fields) = open_or_create_index_at(&staging)?;
    let count = ingest_warc(&index, &fields, archive_path)
        .context("replay WARC into staging index; active index was not changed")?;
    drop(fields);
    drop(index);

    let backup = if active.exists() {
        let timestamp = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap_or_default().as_secs();
        let mut candidate = data_dir.join(format!("index.backup-{timestamp}"));
        let mut suffix = 1u32;
        while candidate.exists() {
            candidate = data_dir.join(format!("index.backup-{timestamp}-{suffix}"));
            suffix = suffix.saturating_add(1);
        }
        Some(candidate)
    } else { None };

    let backup_name = backup.as_ref()
        .map(|path| path.file_name().and_then(|name| name.to_str()).map(str::to_owned))
        .flatten();
    let mut journal = RebuildActivationJournal {
        phase: RebuildActivationPhase::Prepared,
        backup_name,
    };
    write_rebuild_activation_journal(data_dir, &journal)?;

    if let Some(backup_path) = backup.as_ref() {
        fs::rename(&active, backup_path)
            .with_context(|| format!("preserve previous index at {}", backup_path.display()))?;
        sync_rebuild_directory(data_dir)?;
    }
    journal.phase = RebuildActivationPhase::PreviousMoved;
    write_rebuild_activation_journal(data_dir, &journal)?;

    fs::rename(&staging, &active).context("activate rebuilt Tantivy index")?;
    sync_rebuild_directory(data_dir)?;
    journal.phase = RebuildActivationPhase::NewActivated;
    write_rebuild_activation_journal(data_dir, &journal)?;

    let journal_path = rebuild_activation_journal_path(data_dir);
    fs::remove_file(&journal_path).context("remove completed rebuild activation journal")?;
    sync_rebuild_directory(data_dir)?;
    write_warc_checkpoint(data_dir, archive_path, fs::metadata(archive_path)?.len())
        .context("persist WARC replay checkpoint for rebuilt active index")?;
    Ok((count, backup))
}


/// Stable SHA-256 fingerprint of the searchable representation. Exact
/// normalized duplicates collapse; near-duplicates intentionally remain.
fn content_fingerprint(title: &str, body: &str, content_type: &str) -> String {
    let mut digest = Sha256::new();
    for part in [title.trim(), content_type, body] {
        digest.update((part.len() as u64).to_be_bytes());
        digest.update(part.as_bytes());
    }
    format!("{:x}", digest.finalize())
}

/// Video records include publisher metadata in their identity. Two clips on
/// one page can share a title and page text while having different thumbnails,
/// durations or publication dates; hashing only searchable text would collapse
/// those distinct clips into one Tantivy document.
fn video_content_fingerprint(
    source_url: &str,
    title: &str,
    body: &str,
    metadata: &VideoMetadata,
) -> String {
    let mut digest = Sha256::new();
    for part in [
        source_url,
        title.trim(),
        "video",
        body,
        metadata.thumbnail_url.as_deref().unwrap_or(""),
        metadata.duration.as_deref().unwrap_or(""),
        metadata.published_at.as_deref().unwrap_or(""),
    ] {
        digest.update((part.len() as u64).to_be_bytes());
        digest.update(part.as_bytes());
    }
    format!("{:x}", digest.finalize())
}

fn normalize_url(raw: &str) -> Result<(String, String)> {
    let parsed = url_safety::validate_crawl_url(raw)
        .context("document URL failed crawler safety validation")?;
    let host = parsed.host_str()
        .ok_or_else(|| anyhow!("URL has no host"))?
        .to_ascii_lowercase();
    Ok((parsed.to_string(), host))
}

/// Read one line while retaining at most max_bytes. Oversized lines are
/// discarded through their newline without allocating the remainder.
fn read_bounded_line<R: BufRead>(
    reader: &mut R,
    buffer: &mut Vec<u8>,
    max_bytes: usize,
) -> io::Result<Option<bool>> {
    buffer.clear();
    let mut oversized = false;
    let mut saw_bytes = false;

    loop {
        let (consumed, found_newline, chunk, exceeds_limit) = {
            let available = reader.fill_buf()?;
            if available.is_empty() {
                return if !saw_bytes { Ok(None) } else { Ok(Some(!oversized)) };
            }
            let newline = available.iter().position(|byte| *byte == b'\n');
            let consumed = newline.map_or(available.len(), |position| position + 1);
            let remaining = max_bytes.saturating_sub(buffer.len());
            let retained = consumed.min(remaining);
            let chunk = available[..retained].to_vec();
            (consumed, newline.is_some(), chunk, consumed > remaining)
        };

        saw_bytes = true;
        if !oversized {
            if exceeds_limit {
                oversized = true;
                buffer.clear();
            } else {
                buffer.extend_from_slice(&chunk);
            }
        }
        reader.consume(consumed);
        if found_newline {
            return Ok(Some(!oversized));
        }
    }
}


fn truncate_utf8(input: &str, max_bytes: usize) -> &str {
    let mut end = input.len().min(max_bytes);
    while !input.is_char_boundary(end) { end -= 1; }
    &input[..end]
}

// Find a tag's closing '>' without treating a '>' inside a quoted
// attribute value as the end of the tag. Returns an absolute byte offset.
fn find_html_tag_end(input: &str, tag_start: usize) -> Option<usize> {
    let bytes = input.as_bytes();
    if bytes.get(tag_start) != Some(&b'<') { return None; }

    let mut quote = None;
    for (offset, byte) in bytes.iter().enumerate().skip(tag_start + 1) {
        match (quote, *byte) {
            (Some(delimiter), value) if value == delimiter => quote = None,
            (Some(_), _) => {}
            (None, b'\'' | b'"') => quote = Some(*byte),
            (None, b'>') => return Some(offset),
            _ => {}
        }
    }
    None
}

fn find_raw_text_close(lower: &str, from: usize, tag_name: &str) -> Option<usize> {
    let needle = format!("</{tag_name}");
    let mut search_from = from;
    while let Some(relative) = lower.get(search_from..)?.find(&needle) {
        let candidate = search_from + relative;
        let after_name = candidate + needle.len();
        let boundary = lower.as_bytes().get(after_name).copied();
        if matches!(boundary, Some(b'>') | Some(b'/') | Some(b' ') | Some(b'\t') | Some(b'\r') | Some(b'\n')) {
            return Some(candidate);
        }
        search_from = after_name;
    }
    None
}

fn html_to_text(input: &str) -> String {
    let lower = input.to_ascii_lowercase();
    let mut output = String::with_capacity(input.len().min(MAX_BODY_BYTES));
    let mut position = 0usize;

    while position < input.len() && output.len() < MAX_BODY_BYTES {
        let remaining = &input[position..];
        if remaining.starts_with("<!--") {
            if let Some(end) = remaining.find("-->") {
                position += end + 3;
            } else {
                break;
            }
            continue;
        }

        if remaining.starts_with('<') {
            let Some(tag_end) = find_html_tag_end(input, position) else { break };
            let tag_source = &input[position + 1..tag_end];
            let tag = tag_source.trim_start_matches('/').trim_start();
            let tag_name = tag.split(|ch: char| ch.is_ascii_whitespace() || ch == '/' || ch == '>')
                .next().unwrap_or("").to_ascii_lowercase();
            position = tag_end + 1;

            if tag_source.trim_start().starts_with('/') {
                output.push(' ');
                continue;
            }
            if tag_name == "script" || tag_name == "style" || tag_name == "noscript" {
                if let Some(close_at) = find_raw_text_close(&lower, position, &tag_name) {
                    if let Some(close_end) = find_html_tag_end(input, close_at) {
                        position = close_end + 1;
                    } else {
                        break;
                    }
                } else {
                    break;
                }
                output.push(' ');
            } else {
                output.push(' ');
            }
            continue;
        }

        let Some(ch) = remaining.chars().next() else { break };
        output.push(ch);
        position += ch.len_utf8();
    }

    let decoded = html_escape::decode_html_entities(&output);
    let normalized = decoded.split_whitespace().collect::<Vec<_>>().join(" ");
    truncate_utf8(&normalized, MAX_BODY_BYTES).to_owned()
}

fn extract_html_title(input: &str) -> Option<String> {
    let lower = input.to_ascii_lowercase();
    let mut search_from = 0usize;
    while let Some(relative) = lower[search_from..].find("<title") {
        let start = search_from + relative;
        let after_name = start + "<title".len();
        let boundary = lower.as_bytes().get(after_name).copied();
        if !matches!(boundary, Some(b'>') | Some(b'/') | Some(b' ') | Some(9) | Some(13) | Some(10)) {
            search_from = after_name;
            continue;
        }
        let open_end = find_html_tag_end(input, start)? + 1;
        let close = lower[open_end..].find("</title")? + open_end;
        let title = html_to_text(&input[open_end..close]);
        let title = title.trim();
        if title.is_empty() { return None; }
        return Some(truncate_utf8(title, MAX_TITLE_BYTES).to_owned());
    }
    None
}


fn extract_html_description(input: &str) -> Option<String> {
    let lower = input.to_ascii_lowercase();
    let mut search_from = 0usize;
    let mut open_graph = None;
    let mut twitter = None;
    while let Some(relative) = lower.get(search_from..)?.find("<meta") {
        let start = search_from + relative;
        let boundary = lower.as_bytes().get(start + 5).copied();
        if !matches!(boundary, Some(b'>') | Some(b'/') | Some(b' ') | Some(b'\t') | Some(b'\r') | Some(b'\n')) {
            search_from = start + 5;
            continue;
        }
        let end = find_html_tag_end(input, start)?;
        let tag = &input[start..=end];
        search_from = end + 1;
        let name = html_attribute(tag, "name").unwrap_or("").trim();
        let property = html_attribute(tag, "property").unwrap_or("").trim();
        let key = if name.eq_ignore_ascii_case("description") { 1 }
            else if property.eq_ignore_ascii_case("og:description") { 2 }
            else if name.eq_ignore_ascii_case("twitter:description") { 3 }
            else { continue };
        let Some(raw) = html_attribute(tag, "content") else { continue };
        let value = html_to_text(raw);
        let value = value.trim();
        if value.is_empty() { continue; }
        let value = truncate_utf8(value, MAX_DESCRIPTION_BYTES).to_owned();
        match key {
            1 => return Some(value),
            2 if open_graph.is_none() => open_graph = Some(value),
            3 if twitter.is_none() => twitter = Some(value),
            _ => {}
        }
    }
    open_graph.or(twitter)
}

fn extract_html_social_title(input: &str) -> Option<String> {
    let lower = input.to_ascii_lowercase();
    let mut search_from = 0usize;
    while let Some(relative) = lower.get(search_from..)?.find("<meta") {
        let start = search_from + relative;
        let boundary = lower.as_bytes().get(start + 5).copied();
        if !matches!(boundary, Some(b'>') | Some(b'/') | Some(b' ') | Some(b'\t') | Some(b'\r') | Some(b'\n')) {
            search_from = start + 5;
            continue;
        }
        let end = find_html_tag_end(input, start)?;
        let tag = &input[start..=end];
        search_from = end + 1;
        if !html_attribute(tag, "property").is_some_and(|value| value.eq_ignore_ascii_case("og:title")) {
            continue;
        }
        let Some(raw) = html_attribute(tag, "content") else { continue };
        let title = html_to_text(raw);
        let title = title.trim();
        if !title.is_empty() {
            return Some(truncate_utf8(title, MAX_TITLE_BYTES).to_owned());
        }
    }
    None
}

pub fn decode_response_text(content_type: &str, bytes: &[u8]) -> Option<String> {
    let charset = content_type.split(';').skip(1)
        .filter_map(|part| part.trim().split_once('='))
        .find(|(name, _)| name.trim().eq_ignore_ascii_case("charset"))
        .map(|(_, value)| value.trim().trim_matches(['"', '\'']));
    let encoding = match charset {
        Some(label) => encoding_rs::Encoding::for_label(label.as_bytes())?,
        None => encoding_rs::UTF_8,
    };
    let (decoded, had_errors) = encoding.decode_without_bom_handling(bytes);
    if had_errors { return None; }
    Some(decoded.into_owned())
}

fn html_attribute<'a>(tag: &'a str, wanted: &str) -> Option<&'a str> {
    let bytes = tag.as_bytes();
    let mut position = 1usize;
    while position < bytes.len() && !bytes[position].is_ascii_whitespace() && bytes[position] != b'>' {
        position += 1;
    }
    while position < bytes.len() {
        while position < bytes.len() && (bytes[position].is_ascii_whitespace() || bytes[position] == b'/') {
            position += 1;
        }
        if position >= bytes.len() || bytes[position] == b'>' { break; }
        let name_start = position;
        while position < bytes.len()
            && !bytes[position].is_ascii_whitespace()
            && !matches!(bytes[position], b'=' | b'/' | b'>')
        {
            position += 1;
        }
        if name_start == position { position += 1; continue; }
        let name = &tag[name_start..position];
        while position < bytes.len() && bytes[position].is_ascii_whitespace() { position += 1; }
        if position >= bytes.len() || bytes[position] != b'=' { continue; }
        position += 1;        while position < bytes.len() && bytes[position].is_ascii_whitespace() { position += 1; }        if position >= bytes.len() { break; }
        let value = if bytes[position] == b'"' || bytes[position] == b'\'' {
            let quote = bytes[position];
            position += 1;
            let start = position;
            while position < bytes.len() && bytes[position] != quote { position += 1; }
            let end = position;
            if position < bytes.len() { position += 1; }
            &tag[start..end]
        } else {
            let start = position;
            while position < bytes.len() && !bytes[position].is_ascii_whitespace() && bytes[position] != b'>' {
                position += 1;
            }
            &tag[start..position]
        };
        if name.eq_ignore_ascii_case(wanted) { return Some(value); }
    }
    None
}

/// Detect video-bearing pages from metadata that is already present in
/// the fetched HTML. This deliberately does not execute JavaScript or persist
/// short-lived media URLs; playback resolves the source page on demand.
fn jsonld_has_video_object(value: &serde_json::Value) -> bool {
    match value {
        serde_json::Value::Array(items) => items.iter().any(jsonld_has_video_object),
        serde_json::Value::Object(object) => {
            let is_video_type = |value: &str| {
                let value = value.trim_end_matches('/');
                value.eq_ignore_ascii_case("VideoObject")
                    || value.rsplit(['/', '#']).next()
                        .is_some_and(|tail| tail.eq_ignore_ascii_case("VideoObject"))
            };
            let is_video = object.get("@type").is_some_and(|kind| match kind {
                serde_json::Value::String(value) => is_video_type(value),
                serde_json::Value::Array(values) => values.iter().any(|value| {
                    value.as_str().is_some_and(is_video_type)
                }),
                _ => false,
            });
            let has_source = ["contentUrl", "embedUrl", "thumbnailUrl"]
                .iter()
                .any(|key| object.get(*key).is_some_and(|value| match value {
                    serde_json::Value::String(text) => !text.trim().is_empty(),
                    serde_json::Value::Array(items) => items.iter().any(|item| {
                        item.as_str().is_some_and(|text| !text.trim().is_empty())
                    }),
                    _ => false,
                }));
            (is_video && has_source) || object.values().any(jsonld_has_video_object)
        }
        _ => false,
    }
}

/// Parse actual JSON-LD script blocks instead of matching arbitrary page text.
/// This avoids classifying pages whose visible text merely mentions
/// "VideoObject" and "contentUrl" as video pages.
fn html_has_jsonld_video_object(input: &str) -> bool {
    let lower = input.to_ascii_lowercase();
    let mut search_from = 0usize;
    while let Some(relative) = lower.get(search_from..).and_then(|tail| tail.find("<script")) {
        let start = search_from + relative;
        let Some(open_end) = find_html_tag_end(input, start) else { break };
        let tag = &input[start..=open_end];
        search_from = open_end + 1;
        let script_type = html_attribute(tag, "type").unwrap_or("").trim();
        if !script_type.eq_ignore_ascii_case("application/ld+json") { continue; }
        let Some(close_start) = find_raw_text_close(&lower, search_from, "script") else { break };
        let Some(close_end) = find_html_tag_end(input, close_start) else { break };
        let json = input[search_from..close_start].trim();
        search_from = close_end + 1;
        if json.len() > 256 * 1024 { continue; }
        if serde_json::from_str::<serde_json::Value>(json)
            .is_ok_and(|value| jsonld_has_video_object(&value))
        {
            return true;
        }
    }
    false
}

#[derive(Debug, Clone, Default, PartialEq, Eq)]
struct VideoMetadata {
    title: Option<String>,
    description: Option<String>,
    thumbnail_url: Option<String>,
    duration: Option<String>,
    published_at: Option<String>,
}

fn jsonld_string(value: &serde_json::Value) -> Option<String> {
    match value {
        serde_json::Value::String(text) if !text.trim().is_empty() => Some(text.trim().to_owned()),
        serde_json::Value::Object(object) => object.get("@value").and_then(jsonld_string)
            .or_else(|| object.get("url").and_then(jsonld_string)),
        serde_json::Value::Array(items) => items.iter().find_map(jsonld_string),
        _ => None,
    }
}

fn is_jsonld_video_object(object: &serde_json::Map<String, serde_json::Value>) -> bool {
    object.get("@type").is_some_and(|kind| match kind {
        serde_json::Value::String(value) => value.rsplit(['/', '#']).next().is_some_and(|tail| tail.eq_ignore_ascii_case("VideoObject")),
        serde_json::Value::Array(values) => values.iter().any(|value| value.as_str().is_some_and(|text| text.rsplit(['/', '#']).next().is_some_and(|tail| tail.eq_ignore_ascii_case("VideoObject")))),
        _ => false,
    })
}

fn jsonld_has_video_source(object: &serde_json::Map<String, serde_json::Value>) -> bool {
    ["contentUrl", "embedUrl", "thumbnailUrl"].iter().any(|key| object.get(*key).is_some_and(|value| match value {
        serde_json::Value::String(text) => !text.trim().is_empty(),
        serde_json::Value::Array(items) => items.iter().any(|item| item.as_str().is_some_and(|text| !text.trim().is_empty())),
        _ => false,
    }))
}

fn collect_jsonld_videos<'a>(value: &'a serde_json::Value, output: &mut Vec<&'a serde_json::Map<String, serde_json::Value>>) {
    if output.len() >= MAX_VIDEO_OBJECTS_PER_PAGE { return; }
    match value {
        serde_json::Value::Array(items) => for item in items {
            collect_jsonld_videos(item, output);
            if output.len() >= MAX_VIDEO_OBJECTS_PER_PAGE { break; }
        },
        serde_json::Value::Object(object) => {
            if is_jsonld_video_object(object) && jsonld_has_video_source(object) {
                output.push(object);
                if output.len() >= MAX_VIDEO_OBJECTS_PER_PAGE { return; }
            }
            for child in object.values() {
                collect_jsonld_videos(child, output);
                if output.len() >= MAX_VIDEO_OBJECTS_PER_PAGE { break; }
            }
        },
        _ => {}
    }
}

fn jsonld_video_identity(
    video: &serde_json::Map<String, serde_json::Value>,
    page_url: Option<&str>,
) -> Option<String> {
    // Only stable public page identities are used for deduplication.
    // Never use contentUrl/embedUrl: those may be transient media endpoints.
    ["@id", "url"]
        .iter()
        .filter_map(|key| video.get(*key))
        .find_map(|value| {
            let candidate = jsonld_string(value)?;
            resolve_metadata_url(candidate, page_url)
        })
}

fn safe_metadata_url(value: Option<String>) -> Option<String> {
    let value = value?;
    if value.len() > MAX_URL_BYTES { return None; }
    let parsed = url_safety::validate_crawl_url(&value).ok()?;
    Some(parsed.to_string())
}

/// Extract page-level Open Graph/Twitter values once. These can fill gaps
/// in individual JSON-LD VideoObjects, but never overwrite publisher-specific
/// fields already present on a video object.
fn extract_open_graph_video_metadata(input: &str) -> VideoMetadata {
    let lower = input.to_ascii_lowercase();
    let mut metadata = VideoMetadata::default();
    let mut position = 0usize;
    while let Some(relative) = lower.get(position..).and_then(|tail| tail.find("<meta")) {
        let start = position + relative;
        let Some(end) = find_html_tag_end(input, start) else { break };
        let tag = &input[start..=end];
        position = end + 1;
        let key = html_attribute(tag, "property").or_else(|| html_attribute(tag, "name")).unwrap_or("").trim().to_ascii_lowercase();
        let value = html_attribute(tag, "content").map(html_escape::decode_html_entities).map(|text| text.trim().to_owned()).filter(|text| !text.is_empty());
        match key.as_str() {
            "og:title" | "twitter:title" if metadata.title.is_none() => metadata.title = value.map(|text| truncate_utf8(&text, MAX_TITLE_BYTES).to_owned()),
            "og:description" | "twitter:description" if metadata.description.is_none() => metadata.description = value.map(|text| truncate_utf8(&text, MAX_DESCRIPTION_BYTES).to_owned()),
            "og:image" | "og:image:url" | "twitter:image" if metadata.thumbnail_url.is_none() => metadata.thumbnail_url = safe_metadata_url(value),
            "video:duration" if metadata.duration.is_none() => metadata.duration = value.map(|text| truncate_utf8(&text, 128).to_owned()),
            "article:published_time" | "og:video:release_date" if metadata.published_at.is_none() => metadata.published_at = value.map(|text| truncate_utf8(&text, 128).to_owned()),
            _ => {}
        }
    }
    metadata
}

fn resolve_metadata_url(value: String, page_url: Option<&str>) -> Option<String> {
    if let Some(page_url) = page_url {
        let base = url_safety::validate_crawl_url(page_url).ok()?;
        let joined = base.join(value.trim()).ok()?;
        return safe_metadata_url(Some(joined.to_string()));
    }
    safe_metadata_url(Some(value))
}

fn safe_jsonld_thumbnail_url(value: &serde_json::Value, page_url: Option<&str>) -> Option<String> {
    match value {
        serde_json::Value::String(candidate) => {
            resolve_metadata_url(candidate.clone(), page_url)
        }
        serde_json::Value::Object(object) => object
            .get("@value")
            .and_then(|nested| safe_jsonld_thumbnail_url(nested, page_url))
            .or_else(|| object.get("url").and_then(|nested| safe_jsonld_thumbnail_url(nested, page_url))),
        serde_json::Value::Array(items) => items
            .iter()
            .find_map(|item| safe_jsonld_thumbnail_url(item, page_url)),
        _ => None,
    }
}


/// Extract Google Video Sitemap entries without retaining media/player URLs.
fn extract_video_sitemap_entries(input: &str) -> Vec<(String, VideoMetadata)> {
    let lower = input.to_ascii_lowercase();
    let mut entries = Vec::new();
    let mut position = 0usize;
    while entries.len() < MAX_VIDEO_OBJECTS_PER_PAGE {
        let Some(relative) = lower.get(position..).and_then(|tail| tail.find("<video:video")) else { break };
        let start = position + relative;
        let Some(open_end) = lower[start..].find('>').map(|offset| start + offset) else { break };
        let Some(close_relative) = lower[open_end + 1..].find("</video:video>") else { break };
        let close_start = open_end + 1 + close_relative;
        let close_end = close_start + "</video:video>".len();
        let video_block = &input[open_end + 1..close_start];
        let url_start = lower[..start].rfind("<url").unwrap_or(start);
        let url_end = lower[close_end..].find("</url>").map(|offset| close_end + offset);
        let page_url = url_end.and_then(|end| extract_xml_element_text(&input[url_start..end], "loc"))
            .and_then(|value| {
                let decoded = html_escape::decode_html_entities(value.trim()).to_string();
                url_safety::validate_crawl_url(&decoded).ok().map(|url| url.to_string())
            });
        if let Some(page_url) = page_url {
            let thumbnail = extract_xml_element_text(video_block, "video:thumbnail_loc")
                .and_then(|value| resolve_metadata_url(html_escape::decode_html_entities(value.trim()).to_string(), Some(&page_url)));
            let metadata = VideoMetadata {
                title: extract_xml_element_text(video_block, "video:title")
                    .map(|value| truncate_utf8(html_escape::decode_html_entities(value.trim()).trim(), MAX_TITLE_BYTES).to_owned())
                    .filter(|value| !value.is_empty()),
                description: extract_xml_element_text(video_block, "video:description")
                    .map(|value| truncate_utf8(html_escape::decode_html_entities(value.trim()).trim(), MAX_DESCRIPTION_BYTES).to_owned())
                    .filter(|value| !value.is_empty()),
                thumbnail_url: thumbnail,
                duration: extract_xml_element_text(video_block, "video:duration").map(|value| truncate_utf8(value.trim(), 128).to_owned()),
                published_at: extract_xml_element_text(video_block, "video:publication_date").map(|value| truncate_utf8(value.trim(), 128).to_owned()),
            };
            if metadata.title.as_ref().is_some_and(|title| !title.is_empty()) {
                entries.push((page_url, metadata));
            }
        }
        position = close_end;
    }
    entries
}

fn extract_xml_element_text(input: &str, tag_name: &str) -> Option<String> {
    let lower = input.to_ascii_lowercase();
    let opening = format!("<{tag_name}");
    let closing = format!("</{tag_name}>");
    let start = lower.find(&opening)?;
    let open_end = start + opening.len();
    if !matches!(lower.as_bytes().get(open_end), Some(b'>') | Some(b' ') | Some(b'\t') | Some(b'\r') | Some(b'\n')) {
        return None;
    }
    let content_start = lower[open_end..].find('>')? + open_end + 1;
    let content_end = lower[content_start..].find(&closing)? + content_start;
    Some(input[content_start..content_end].trim().trim_start_matches("<![CDATA[").trim_end_matches("]]>").trim().to_owned())
}

#[cfg(test)]
fn extract_html_video_metadata(input: &str) -> Vec<VideoMetadata> {
    extract_html_video_metadata_for_page(input, None)
}

fn extract_html_video_metadata_for_page(input: &str, page_url: Option<&str>) -> Vec<VideoMetadata> {
    let page_metadata = extract_open_graph_video_metadata(input);
    let lower = input.to_ascii_lowercase();
    let mut videos = Vec::new();
    let mut seen_video_identities: Vec<String> = Vec::new();
    let mut search_from = 0usize;
    while let Some(relative) = lower.get(search_from..).and_then(|tail| tail.find("<script")) {
        let start = search_from + relative;
        let Some(open_end) = find_html_tag_end(input, start) else { break };
        let tag = &input[start..=open_end];
        search_from = open_end + 1;
        if !html_attribute(tag, "type").unwrap_or("").trim().eq_ignore_ascii_case("application/ld+json") { continue; }
        let Some(close_start) = find_raw_text_close(&lower, search_from, "script") else { break };
        let Some(close_end) = find_html_tag_end(input, close_start) else { break };
        let json = input[search_from..close_start].trim();
        search_from = close_end + 1;
        if json.len() > 256 * 1024 { continue; }
        let Ok(value) = serde_json::from_str::<serde_json::Value>(json) else { continue };
        let mut found = Vec::new();
        collect_jsonld_videos(&value, &mut found);
        for video in found {
            if let Some(identity) = jsonld_video_identity(video, page_url) {
                if seen_video_identities.iter().any(|seen| seen == &identity) {
                    continue;
                }
                seen_video_identities.push(identity);
            }
            let mut metadata = VideoMetadata {
                title: video.get("name").and_then(jsonld_string).or_else(|| video.get("headline").and_then(jsonld_string)).map(|text| truncate_utf8(&text, MAX_TITLE_BYTES).to_owned()),
                description: video.get("description").and_then(jsonld_string).map(|text| truncate_utf8(&text, MAX_DESCRIPTION_BYTES).to_owned()),
                thumbnail_url: video.get("thumbnailUrl").and_then(|value| safe_jsonld_thumbnail_url(value, page_url)).or_else(|| video.get("thumbnail").and_then(|value| safe_jsonld_thumbnail_url(value, page_url))),
                duration: video.get("duration").and_then(jsonld_string).map(|text| truncate_utf8(&text, 128).to_owned()),
                published_at: video.get("uploadDate").and_then(jsonld_string).or_else(|| video.get("datePublished").and_then(jsonld_string)).map(|text| truncate_utf8(&text, 128).to_owned()),
            };
            if metadata.title.is_none() { metadata.title = page_metadata.title.clone(); }
            if metadata.description.is_none() { metadata.description = page_metadata.description.clone(); }
            if metadata.thumbnail_url.is_none() { metadata.thumbnail_url = page_metadata.thumbnail_url.clone(); }
            if metadata.duration.is_none() { metadata.duration = page_metadata.duration.clone(); }
            if metadata.published_at.is_none() { metadata.published_at = page_metadata.published_at.clone(); }
            videos.push(metadata);
            if videos.len() >= MAX_VIDEO_OBJECTS_PER_PAGE { break; }
        }
        if videos.len() >= MAX_VIDEO_OBJECTS_PER_PAGE { break; }
    }
    if !videos.is_empty() { return videos; }

    // Native HTML video elements often expose a stable poster image even
    // when the page has no JSON-LD or Open Graph video metadata. Keep the
    // poster only; never persist the media src from <video> or <source>.
    let mut poster_videos = Vec::new();
    let mut seen_poster_urls: Vec<String> = Vec::new();
    let mut poster_search_from = 0usize;
    while poster_videos.len() < MAX_VIDEO_OBJECTS_PER_PAGE {
        let Some(relative) = lower.get(poster_search_from..).and_then(|tail| tail.find("<video")) else { break };
        let start = poster_search_from + relative;
        let boundary = lower.as_bytes().get(start + "<video".len()).copied();
        if !matches!(boundary, Some(b'>') | Some(b'/') | Some(b' ') | Some(b'\t') | Some(b'\r') | Some(b'\n')) {
            poster_search_from = start + "<video".len();
            continue;
        }
        let Some(end) = find_html_tag_end(input, start) else { break };
        let tag = &input[start..=end];
        poster_search_from = end + 1;
        let Some(poster) = html_attribute(tag, "poster")
            .map(html_escape::decode_html_entities)
            .map(|value| value.trim().to_owned())
            .filter(|value| !value.is_empty())
        else { continue };
        // Do not emit duplicate native-video records for repeated poster
        // URLs. Keep distinct posters: they may represent separate clips.
        let Some(poster_url) = resolve_metadata_url(poster, page_url) else { continue };
        if seen_poster_urls.iter().any(|seen| seen == &poster_url) {
            continue;
        }
        seen_poster_urls.push(poster_url.clone());

        let mut metadata = page_metadata.clone();
        // A poster attached directly to this <video> is more specific than
        // a page-wide social preview image, so prefer it when it is safe.
        metadata.thumbnail_url = Some(poster_url);
        poster_videos.push(metadata);
    }
    if !poster_videos.is_empty() { return poster_videos; }
    vec![page_metadata]
}

const PRIMARY_VIDEO_MARKER: &str = "primary-video-v1";

/// Reject explicit search/navigation URLs while retaining real video IDs
/// and ordinary watch-page parameters. Discovery may still use sitemaps.
fn video_navigation_url(url: &Url) -> bool {
    let path=url.path().to_ascii_lowercase();
    if path.split('/').any(|p| matches!(p,"search"|"category"|"categories"|"tag"|"tags"|"hashtags"|"playlist"|"playlists")) {
        return true;
    }
    url.query_pairs().any(|(key,_)| matches!(key.to_ascii_lowercase().as_str(),
        "search"|"search_query"|"title_op"|"sort"|"order"|"page"|"offset"))
}

/// Only fetched, single-video watch pages qualify; generic embedded videos do not.
fn primary_video_page(input: &str, url: &str, entries: &[(String, VideoMetadata)]) -> bool {
    if entries.len()!=1 || !html_has_video_metadata(input) { return false; }
    let Ok(parsed)=Url::parse(url) else { return false };
    if parsed.scheme()!="https" || video_navigation_url(&parsed) { return false; }
    let host=parsed.host_str().unwrap_or("").to_ascii_lowercase();
    let blocked_hosts=["wikipedia.org","wikimedia.org","blogspot.com","wordpress.com","reddit.com","quora.com","medium.com"];
    if blocked_hosts.iter().any(|h| host==*h || host.ends_with(&format!(".{h}"))) { return false; }
    let path=parsed.path().to_ascii_lowercase();
    let parts: Vec<&str>=path.split('/').filter(|s|!s.is_empty()).collect();
    let blocked=["wiki","blog","blogs","article","articles","forum","forums","review","reviews","news","posts","threads"];
    if parts.iter().any(|part|blocked.contains(part)) { return false; }
    let mut explicit_video=false;
    let lower=input.to_ascii_lowercase();
    let mut cursor=0usize;
    while let Some(relative)=lower.get(cursor..).and_then(|tail|tail.find("<meta")) {
        let start=cursor+relative;
        let Some(end)=find_html_tag_end(input,start) else { break };
        let tag=&input[start..=end]; cursor=end+1;
        let key=html_attribute(tag,"property").or_else(||html_attribute(tag,"name")).unwrap_or("").to_ascii_lowercase();
        let value=html_attribute(tag,"content").unwrap_or("").trim().to_ascii_lowercase();
        if key=="og:type" {
            // Contradictory non-video page types cannot establish a primary video.
            if !matches!(value.as_str(), "video" | "video.movie" | "video.episode" | "video.tv_show" | "video.other") {
                return false;
            }
            explicit_video = true;
        }
    }
    // Match item-shaped paths, not bare collections or athlete/player profiles.
    let shaped=parts.windows(2).any(|pair|matches!(pair[0],"watch"|"watch-online"|"video"|"videos"|"episode"|"episodes"|"on-demand"|"shorts"|"reel"|"reels"|"details"))
        || parts.iter().any(|p|p.starts_with("episode-") || p.starts_with("watch-"))
        || (matches!(host.as_str(), "youtube.com"|"www.youtube.com"|"m.youtube.com")
            && path=="/watch" && parsed.query_pairs().any(|(key,value)| key=="v"
                && value.len()==11 && value.bytes().all(|b|b.is_ascii_alphanumeric()||b==b'-'||b==b'_')));
    let metadata=&entries[0].1;
    let titled=metadata.title.as_deref().is_some_and(|v|!v.trim().is_empty());
    let thumb=metadata.thumbnail_url.as_deref().is_some_and(|v|v.starts_with("https://"));
    (explicit_video || shaped) && titled && thumb
}

fn html_has_video_metadata(input: &str) -> bool {
    let lower = input.to_ascii_lowercase();
    if html_has_jsonld_video_object(input) {
        return true;
    }

    // Follow element context in one pass: a source nested in <video>
    // is video evidence even when its URL has no extension or MIME hint.
    // Do not interpret source tags inside scripts or comments as elements.
    let mut position = 0usize;
    let mut media_context = "";
    while let Some(relative) = lower.get(position..).and_then(|tail| tail.find('<')) {
        let start = position + relative;
        if lower[start..].starts_with("<!--") {
            let Some(close) = lower[start+4..].find("-->") else { break };
            position = start + 4 + close + 3;
            continue;
        }
        let Some(end) = find_html_tag_end(input, start) else { break };
        let tag = &input[start..=end];
        position = end + 1;
        let tag_source = lower[start+1..end].trim_start();
        let closing = tag_source.starts_with('/');
        let name = tag_source.trim_start_matches('/').trim_start()
            .split(|ch: char| ch.is_ascii_whitespace() || ch == '/')
            .next().unwrap_or("");
        if closing {
            if matches!(name, "video" | "audio" | "picture") && media_context == name {
                media_context = "";
            }
            continue;
        }
        if matches!(name, "script" | "style" | "textarea" | "title") {
            let Some(close) = find_raw_text_close(&lower, position, name) else { break };
            let Some(close_end) = find_html_tag_end(input, close) else { break };
            position = close_end + 1;
            continue;
        }
        if matches!(name, "video" | "audio" | "picture") {
            media_context = name;
        }
        if name == "meta" {
            let key = html_attribute(tag, "property")
                .or_else(|| html_attribute(tag, "name"))
                .unwrap_or("")
                .to_ascii_lowercase();
            let content = html_attribute(tag, "content").unwrap_or("").trim();
            if matches!(key.as_str(), "og:video" | "og:video:url" | "og:video:secure_url" | "twitter:player:stream")
                && Url::parse(content).is_ok_and(|url| matches!(url.scheme(), "http" | "https"))
            {
                return true;
            }
        } else if name == "video" || name == "source" {
            if matches!(media_context, "audio" | "picture") {
                continue;
            }
            let media_type = html_attribute(tag, "type").unwrap_or("")
                .split(';').next().unwrap_or("").trim().to_ascii_lowercase();
            if let Some(url) = html_attribute(tag, "src")
                .and_then(|src| Url::parse(src).ok())
                .filter(|url| matches!(url.scheme(), "http" | "https"))
            {
                let path = url.path().to_ascii_lowercase();
                let audio_path = [".mp3", ".m4a", ".aac", ".wav", ".oga", ".flac", ".opus"]
                    .iter().any(|ext| path.ends_with(*ext));
                let video_path = [".mp4", ".m4v", ".webm", ".mov", ".ogv"]
                    .iter().any(|ext| path.ends_with(*ext));
                if !audio_path && !media_type.starts_with("audio/")
                    && !media_type.starts_with("image/")
                    && (media_context == "video" || media_type.starts_with("video/")
                        || (media_type.is_empty() && video_path))
                {
                    return true;
                }
            }
        } else if name == "iframe" {
            let src = html_attribute(tag, "src").unwrap_or("").to_ascii_lowercase();
            if src.contains("/embed/") || src.contains("video.php") || src.contains("/videos/") {
                return true;
            }
        }
    }
    false
}

/// Resolve a publisher-declared canonical link against the fetched page.
/// Invalid, unsafe, or malformed declarations are ignored and the fetched URL
/// remains the indexing fallback.
fn extract_html_canonical_url(input: &str, page_url: &str) -> Option<String> {
    let base = url_safety::validate_crawl_url(page_url).ok()?;
    let lower = input.to_ascii_lowercase();
    let mut search_from = 0usize;
    while let Some(relative) = lower.get(search_from..)?.find("<link") {
        let start = search_from + relative;
        let boundary = lower.as_bytes().get(start + 5).copied();
        if !matches!(boundary, Some(b'>') | Some(b'/') | Some(b' ') | Some(b'\t') | Some(b'\r') | Some(b'\n')) {
            search_from = start + 5;
            continue;
        }
        let end = find_html_tag_end(input, start)?;
        let tag = &input[start..=end];
        search_from = end + 1;
        let rel = html_attribute(tag, "rel").unwrap_or("");
        if !rel.split_ascii_whitespace().any(|token| token.eq_ignore_ascii_case("canonical")) {
            continue;
        }
        let href = html_attribute(tag, "href")?;
        let href = html_escape::decode_html_entities(href);
        let joined = base.join(href.trim()).ok()?;
        let canonical = url_safety::canonicalize_discovery_url(joined.as_str()).ok()?;
        if canonical.as_str().len() > MAX_URL_BYTES { return None; }
        return Some(canonical.to_string());
    }
    None
}

fn html_has_noindex(input: &str) -> bool {
    let lower = input.to_ascii_lowercase();
    let mut search_from = 0usize;
    while let Some(relative) = lower[search_from..].find("<meta") {
        let start = search_from + relative;
        let boundary = lower.as_bytes().get(start + 5).copied();
        if !matches!(boundary, Some(b'>') | Some(b'/') | Some(b' ') | Some(b'\t') | Some(b'\r') | Some(b'\n')) {
            search_from = start + 5;
            continue;
        }
        let Some(end) = find_html_tag_end(&lower, start) else { break };
        let tag = &lower[start..=end];
        let name = html_attribute(tag, "name").unwrap_or("");
        if name == "robots" || name.starts_with("mobsterbot") {
            let content = html_attribute(tag, "content").unwrap_or("");
            if content.split(|ch: char| ch == ',' || ch.is_ascii_whitespace())
                .any(|directive| directive == "noindex" || directive == "none")
            {
                return true;
            }
        }
        search_from = end + 1;
    }
    false
}

fn html_has_nofollow(input: &str) -> bool {
    let lower = input.to_ascii_lowercase();
    let mut search_from = 0usize;
    while let Some(relative) = lower[search_from..].find("<meta") {
        let start = search_from + relative;
        let boundary = lower.as_bytes().get(start + 5).copied();
        if !matches!(boundary, Some(b'>') | Some(b'/') | Some(b' ') | Some(b'\t') | Some(b'\r') | Some(b'\n')) {
            search_from = start + 5;
            continue;
        }
        let Some(end) = find_html_tag_end(&lower, start) else { break };
        let tag = &lower[start..=end];
        let name = html_attribute(tag, "name").unwrap_or("");
        if name == "robots" || name.starts_with("mobsterbot") {
            let content = html_attribute(tag, "content").unwrap_or("");
            if content.split(|ch: char| ch == ',' || ch.is_ascii_whitespace())
                .any(|directive| directive == "nofollow" || directive == "none")
            {
                return true;
            }
        }
        search_from = end + 1;
    }
    false
}

pub fn header_has_nofollow(headers: &[(String, String)]) -> bool {
    headers.iter()
        .filter(|(name, _)| name.eq_ignore_ascii_case("x-robots-tag"))
        .any(|(_, value)| value.split(|ch: char| ch == ',' || ch == ':' || ch.is_ascii_whitespace())
            .any(|directive| directive.eq_ignore_ascii_case("nofollow") || directive.eq_ignore_ascii_case("none")))
}

/// Extract publisher-declared sitemap links from HTML <link rel="sitemap"> tags.
/// This is intentionally separate from ordinary anchor discovery so a sitemap
/// can be queued without treating arbitrary <link> relations as crawl targets.
pub fn extract_html_sitemap_links(input: &str, base_url: &str) -> Vec<String> {
    const MAX_SITEMAPS_PER_PAGE: usize = 20;
    let Ok(base) = url_safety::validate_crawl_url(base_url) else { return Vec::new() };
    if html_has_nofollow(input) { return Vec::new(); }

    let lower = input.to_ascii_lowercase();
    let mut links = Vec::new();
    let mut seen = std::collections::HashSet::new();
    let mut search_from = 0usize;

    while links.len() < MAX_SITEMAPS_PER_PAGE {
        let Some(relative) = lower[search_from..].find("<link") else { break };
        let start = search_from + relative;
        let boundary = lower.as_bytes().get(start + 5).copied();
        if !matches!(boundary, Some(b'>') | Some(b'/') | Some(b' ') | Some(b'\t') | Some(b'\r') | Some(b'\n')) {
            search_from = start + 5;
            continue;
        }
        let Some(end) = find_html_tag_end(&lower, start) else { break };
        let tag = &input[start..=end];
        search_from = end + 1;

        let rel = html_attribute(tag, "rel").unwrap_or("");
        if !rel.split_ascii_whitespace().any(|token| token.eq_ignore_ascii_case("sitemap")) {
            continue;
        }
        let Some(href) = html_attribute(tag, "href") else { continue };
        let href = html_escape::decode_html_entities(href).trim().to_owned();
        if href.is_empty() || href.len() > MAX_URL_BYTES { continue; }
        let Ok(joined) = base.join(&href) else { continue };
        let Ok(normalized) = url_safety::canonicalize_discovery_url(joined.as_str()) else { continue };
        if normalized.as_str().len() <= MAX_URL_BYTES && seen.insert(normalized.as_str().to_owned()) {
            links.push(normalized.to_string());
        }
    }
    links
}

pub fn extract_html_links(input: &str, base_url: &str) -> Vec<String> {
    const MAX_LINKS_PER_PAGE: usize = 1_000;
    let Ok(base) = url_safety::validate_crawl_url(base_url) else { return Vec::new() };
    if html_has_nofollow(input) { return Vec::new(); }

    let lower = input.to_ascii_lowercase();
    let mut links = Vec::new();
    let mut seen = std::collections::HashSet::new();
    let mut search_from = 0usize;

    while links.len() < MAX_LINKS_PER_PAGE {
        let Some(relative) = lower[search_from..].find("<a") else { break };
        let start = search_from + relative;
        let prefix = &lower[search_from..start];
        if let Some(comment_start) = prefix.rfind("<!--") {
            if !prefix[comment_start..].contains("-->") {
                if let Some(comment_end) = lower[start..].find("-->") {
                    search_from = start + comment_end + 3;
                    continue;
                }                break;
            }
        }
        let mut skipped_raw_text = false;
        for tag_name in ["script", "style", "noscript"] {
            let opening = format!("<{tag_name}");
            if let Some(relative_open) = prefix.rfind(&opening) {
                let open_start = search_from + relative_open;
                let after_name = open_start + opening.len();
                let open_boundary = lower.as_bytes().get(after_name).copied();
                if matches!(open_boundary, Some(b'>') | Some(b'/') | Some(b' ') | Some(b'\t') | Some(b'\r') | Some(b'\n')) {
                    if let Some(open_end) = find_html_tag_end(&lower, open_start) {
                        match find_raw_text_close(&lower, open_end + 1, tag_name) {
                            Some(close_start) if close_start >= start => {
                                if let Some(close_end) = find_html_tag_end(&lower, close_start) {
                                    search_from = close_end + 1;
                                    skipped_raw_text = true;
                                    break;
                                }
                            }
                            None => {
                                search_from = lower.len();
                                skipped_raw_text = true;
                                break;
                            }
                            _ => {}
                        }
                    }                }
            }
        }
        if skipped_raw_text { continue; }
        let boundary = lower.as_bytes().get(start + 2).copied();
        if !matches!(boundary, Some(b'>') | Some(b'/') | Some(b' ') | Some(b'\t') | Some(b'\r') | Some(b'\n')) {
            search_from = start + 2;
            continue;
        }
        let Some(end) = find_html_tag_end(&lower, start) else { break };
        let tag = &input[start..=end];
        search_from = end + 1;

        let rel = html_attribute(tag, "rel").unwrap_or("").to_ascii_lowercase();
        if rel.split_ascii_whitespace().any(|token| token == "nofollow") { continue; }
        let Some(href) = html_attribute(tag, "href") else { continue };
        let href = html_escape::decode_html_entities(href).trim().to_owned();
        if href.is_empty() { continue; }

        let Ok(joined) = base.join(&href) else { continue };
        let Ok(normalized) = url_safety::validate_crawl_url(joined.as_str()) else { continue };
        if normalized.as_str().len() <= MAX_URL_BYTES && seen.insert(normalized.as_str().to_owned()) {
            links.push(normalized.to_string());
        }
    }
    links
}

fn header_has_noindex(headers: &[(String, String)]) -> bool {
    headers.iter()
        .filter(|(name, _)| name.eq_ignore_ascii_case("x-robots-tag"))
        .any(|(_, value)| value.split(|ch: char| ch == ',' || ch == ':' || ch.is_ascii_whitespace())
            .any(|directive| directive.eq_ignore_ascii_case("noindex") || directive.eq_ignore_ascii_case("none")))
}

fn ingest_warc(index: &Index, fields: &Fields, input: &Path) -> Result<usize> {
    Ok(ingest_warc_from(index, fields, input, 0)?.0)
}

fn ingest_warc_from(index: &Index, fields: &Fields, input: &Path, start_offset: u64) -> Result<(usize, u64)> {
    let mut writer: IndexWriter = index.writer(50_000_000).context("open index writer")?;
    let mut accepted = 0usize;
    let mut seen_source_urls = std::collections::HashSet::new();
    // Track the canonical URL currently owned by each fetched source during
    // this replay. A publisher may change its canonical declaration over time.
    let mut previous_canonical_urls = std::collections::HashMap::<String, String>::new();
    let mut previous_document_counts = std::collections::HashMap::<String, usize>::new();

    let replay = archive::for_each_response_from(input, start_offset, |response| {
        let (normalized_url, host) = match normalize_url(&response.target_url) {
            Ok(value) => value,
            Err(error) => {
                warn!(url = %response.target_url, %error, "skipping unsafe WARC target during replay");
                return Ok(());
            }
        };

        // Tantivy term deletes only affect committed segments, not documents
        // staged earlier in this writer. Commit before replaying a duplicate
        // source URL so the newer response can reliably replace the old one.
        let duplicate_source_url = !seen_source_urls.insert(normalized_url.clone());
        if duplicate_source_url {
            writer.commit().context("commit WARC replay before replacing a source URL")?;
        }
        // Archive order is chronological. Delete the prior indexed version
        // before deciding whether this newer response is eligible for search.
        // This also removes stale results after redirects, errors or noindex.
        writer.delete_term(Term::from_field_text(fields.source_url, &normalized_url));
        if duplicate_source_url {
            if let Some(previous_canonical_url) = previous_canonical_urls.remove(&normalized_url) {
                writer.delete_term(Term::from_field_text(fields.url, &previous_canonical_url));
            }
            // The return value counts the documents still represented by the
            // replayed archive, not every historical version ever accepted.
            accepted = accepted.saturating_sub(
                previous_document_counts.remove(&normalized_url).unwrap_or(0),
            );
            // Persist both source and prior-canonical deletions before adding
            // the newest response, including when that response is noindex.
            writer.commit().context("commit WARC source replacement deletion")?;
        }
        // Also remove a prior canonical document that may have been created
        // by older ingestion paths or by another fetched URL declaring it.

        let status_code = response.status_line.split_whitespace().nth(1)
            .and_then(|value| value.parse::<u16>().ok());
        if !matches!(status_code, Some(200..=299)) {
            return Ok(());
        }

        let Some(content_type) = unique_content_type(&response.headers) else {
            return Ok(());
        };
        let content_type = content_type.to_ascii_lowercase();
        let is_xml = is_xml_content_type(&content_type);
        if !(is_html_content_type(&content_type) || is_plain_text_content_type(&content_type) || is_xml) {
            return Ok(());
        }

        if !content_encoding_is_identity(&response.headers) || header_has_noindex(&response.headers) {
            return Ok(());
        }

        let Some(raw) = decode_response_text(&content_type, &response.body) else {
            warn!(url = %response.target_url, "skipping response with unsupported charset or invalid text encoding");
            return Ok(());
        };
        let is_html = is_html_content_type(&content_type);
        if is_html && html_has_noindex(&raw) {
            return Ok(());
        }
        let is_video_sitemap = is_xml && raw.to_ascii_lowercase().contains("<video:video");
        let indexed_url = if is_html {
            extract_html_canonical_url(&raw, &normalized_url).unwrap_or_else(|| normalized_url.clone())
        } else {
            normalized_url.clone()
        };
        previous_canonical_urls.insert(normalized_url.clone(), indexed_url.clone());
        let indexed_host = url::Url::parse(&indexed_url).ok()
            .and_then(|url| url.host_str().map(str::to_ascii_lowercase))
            .unwrap_or_else(|| host.clone());
        writer.delete_term(Term::from_field_text(fields.url, &indexed_url));
        let body = if is_html { html_to_text(&raw) } else if is_xml {
            String::new()
        } else {
            truncate_utf8(&raw, MAX_BODY_BYTES).to_owned()
        };
        let page_description = if is_html { extract_html_description(&raw) } else { None };
        let mut searchable_body = String::with_capacity(
            body.len().saturating_add(page_description.as_deref().unwrap_or("").len()).min(MAX_BODY_BYTES),
        );
        if let Some(description) = page_description.as_deref() {
            searchable_body.push_str(truncate_utf8(description, MAX_BODY_BYTES));
            if !body.is_empty() && searchable_body.len() < MAX_BODY_BYTES {
                searchable_body.push(' ');
            }
        }
        if searchable_body.len() < MAX_BODY_BYTES {
            let remaining = MAX_BODY_BYTES.saturating_sub(searchable_body.len());
            searchable_body.push_str(truncate_utf8(&body, remaining));
        }
        let title = if is_html {
            extract_html_title(&raw).or_else(|| extract_html_social_title(&raw))
        } else { None }.unwrap_or_else(|| indexed_host.clone());
        let title = title.trim();
        let content_type = if is_video_sitemap || (is_html && html_has_video_metadata(&raw)) { "video" } else { "web" };
        let video_entries = if is_video_sitemap {
            extract_video_sitemap_entries(&raw)
        } else if is_html && content_type == "video" {
            extract_html_video_metadata_for_page(&raw, Some(&indexed_url))
                .into_iter().map(|metadata| (indexed_url.clone(), metadata)).collect()
        } else if !is_xml {
            vec![(indexed_url.clone(), VideoMetadata::default())]
        } else {
            Vec::new()
        };
        if (searchable_body.is_empty() && content_type != "video") || video_entries.is_empty() { return Ok(()); }
        let primary_video = is_html && content_type=="video"
            && primary_video_page(&raw,&indexed_url,&video_entries)
            && Url::parse(&normalized_url).is_ok_and(|url| !video_navigation_url(&url))
            && indexed_host==host;

        // Delete old page records once per URL, before adding any new entries.
        // Repeating this inside the write loop would delete earlier videos when
        // a sitemap or page declares multiple clips for the same page URL.
        let mut replaced_urls = std::collections::HashSet::new();
        let mut source_accepted = 0usize;
        for (entry_url, _) in &video_entries {
            if replaced_urls.insert(entry_url.clone()) {
                writer.delete_term(Term::from_field_text(fields.url, entry_url));
            }
        }

        for (entry_url, metadata) in video_entries {
            let entry_host = url::Url::parse(&entry_url).ok()
                .and_then(|url| url.host_str().map(str::to_ascii_lowercase))
                .unwrap_or_else(|| indexed_host.clone());
            let indexed_title = metadata.title.as_deref().unwrap_or(title).trim();
            if indexed_title.is_empty() || indexed_title.len() > MAX_TITLE_BYTES { continue; }
            let mut searchable_text = String::with_capacity(searchable_body.len().saturating_add(metadata.description.as_deref().unwrap_or("").len()).min(MAX_BODY_BYTES));
            if let Some(description) = metadata.description.as_deref() {
                searchable_text.push_str(truncate_utf8(description, MAX_BODY_BYTES));
                if !searchable_body.is_empty() && searchable_text.len() < MAX_BODY_BYTES { searchable_text.push(' '); }
            }
            if !primary_video && searchable_text.len() < MAX_BODY_BYTES {
                let remaining = MAX_BODY_BYTES.saturating_sub(searchable_text.len());
                searchable_text.push_str(truncate_utf8(&body, remaining));
            }
            let mut record = TantivyDocument::default();
            record.add_text(fields.title, indexed_title);
            record.add_text(fields.url, &entry_url);
            record.add_text(fields.source_url, &normalized_url);
            record.add_text(fields.host, &entry_host);
            record.add_text(fields.body, &searchable_text);
            if primary_video {
                let cjk = cjk_title_terms(indexed_title);
                if !cjk.is_empty() { record.add_text(fields.body, &cjk); }
            }
            record.add_text(fields.snippet, &searchable_text.chars().take(600).collect::<String>());
            record.add_text(fields.content_type, content_type);
            if let Some(value) = metadata.description.as_deref() { record.add_text(fields.video_description, value); }
            if let Some(value) = metadata.thumbnail_url.as_deref() { record.add_text(fields.thumbnail_url, value); }
            if let Some(value) = metadata.duration.as_deref() { record.add_text(fields.duration, value); }
            if let Some(value) = metadata.published_at.as_deref() { record.add_text(fields.published_at, value); }
            let fingerprint = if content_type == "video" {
                video_content_fingerprint(&entry_url, indexed_title, &searchable_text, &metadata)
            } else {
                content_fingerprint(indexed_title, &searchable_text, content_type)
            };
            writer.delete_term(Term::from_field_text(fields.content_hash, &fingerprint));
            record.add_text(fields.content_hash, &fingerprint);
            if primary_video { record.add_text(fields.content_hash,PRIMARY_VIDEO_MARKER); }
            if content_type == "web" { if let Some(signature) = content_simhash(&searchable_text) { record.add_text(fields.content_hash, &format!("simhash:{signature:016x}")); } }
            record.add_u64(fields.fetched_at, response.fetched_at);
            writer.add_document(record).context("add replayed WARC video document to index")?;
            accepted += 1;
            source_accepted += 1;
        }
        previous_document_counts.insert(normalized_url.clone(), source_accepted);
        Ok(())
    })?;

    writer.commit().context("commit WARC replay batch")?;
    Ok((accepted, replay.end_offset))
}

const WARC_CHECKPOINT_FINGERPRINT_BYTES: u64 = 64 * 1024;

#[derive(Debug, Serialize, Deserialize)]
struct WarcReplayCheckpoint {
    offset: u64,
    archive_len: u64,
    prefix_fingerprint: String,
    #[serde(default)]
    index_generation: String,
}

fn warc_checkpoint_path(data_dir: &Path) -> PathBuf {
    data_dir.join("crawl.warc.offset")
}

fn warc_prefix_fingerprint(archive_path: &Path, offset: u64) -> Result<String> {
    let start = offset.saturating_sub(WARC_CHECKPOINT_FINGERPRINT_BYTES);
    let length = offset.saturating_sub(start);
    let mut file = File::open(archive_path)
        .with_context(|| format!("open WARC archive {} for checkpoint fingerprint", archive_path.display()))?;
    file.seek(SeekFrom::Start(start))?;
    let mut bytes = vec![0u8; usize::try_from(length)?];
    file.read_exact(&mut bytes).context("read WARC checkpoint fingerprint window")?;
    Ok(format!("{:x}", Sha256::digest(&bytes)))
}

fn write_warc_checkpoint(data_dir: &Path, archive_path: &Path, offset: u64) -> Result<()> {
    fs::create_dir_all(data_dir)?;
    let archive_len = fs::metadata(archive_path)
        .with_context(|| format!("read WARC archive metadata {}", archive_path.display()))?
        .len();
    if offset > archive_len {
        return Err(anyhow!("WARC replay checkpoint exceeds archive length"));
    }
    let index_generation = fs::read_to_string(index_generation_path(&data_dir.join("index")))
        .context("read active Tantivy index generation for WARC checkpoint")?;
    let index_generation = index_generation.trim();
    if index_generation.is_empty() {
        return Err(anyhow!("active Tantivy index generation is empty"));
    }
    let checkpoint = WarcReplayCheckpoint {
        offset,
        archive_len,
        prefix_fingerprint: warc_prefix_fingerprint(archive_path, offset)?,
        index_generation: index_generation.to_owned(),
    };
    let path = warc_checkpoint_path(data_dir);
    let temporary = data_dir.join("crawl.warc.offset.tmp");
    let encoded = serde_json::to_vec(&checkpoint)?;
    let mut file = File::create(&temporary)
        .with_context(|| format!("create WARC checkpoint {}", temporary.display()))?;
    file.write_all(&encoded)
        .with_context(|| format!("write WARC checkpoint {}", temporary.display()))?;
    file.sync_all()
        .with_context(|| format!("sync WARC checkpoint {}", temporary.display()))?;
    drop(file);
    fs::rename(&temporary, &path)
        .with_context(|| format!("activate WARC checkpoint {}", path.display()))?;
    // Persist the rename itself so a power loss cannot roll back the directory entry.
    File::open(data_dir)?.sync_all()
        .with_context(|| format!("sync WARC checkpoint directory {}", data_dir.display()))?;
    Ok(())
}

fn read_warc_checkpoint(data_dir: &Path) -> Result<Option<WarcReplayCheckpoint>> {
    let path = warc_checkpoint_path(data_dir);
    if !path.exists() { return Ok(None); }
    let raw = fs::read_to_string(&path)
        .with_context(|| format!("read WARC checkpoint {}", path.display()))?;
    if let Ok(checkpoint) = serde_json::from_str::<WarcReplayCheckpoint>(&raw) {
        return Ok(Some(checkpoint));
    }
    // Legacy offset-only checkpoints have no archive identity. Force one
    // complete replay rather than trusting an unverifiable byte position.
    if raw.trim().parse::<u64>().is_ok() {
        return Ok(None);
    }
    Err(anyhow!("WARC checkpoint must contain valid checkpoint JSON or a legacy byte offset"))
}

fn ingest_warc_incremental(
    archive_path: &Path,
    data_dir: &Path,
) -> Result<usize> {
    let _maintenance_lock = lock_index_maintenance(data_dir)?;
    let (index, fields) = open_or_create_index_under_maintenance_lock(data_dir)?;
    let archive_len = fs::metadata(archive_path)
        .with_context(|| format!("read WARC archive metadata {}", archive_path.display()))?
        .len();
    let checkpoint = read_warc_checkpoint(data_dir)?;
    let active_generation = fs::read_to_string(index_generation_path(&data_dir.join("index")))
        .context("read active Tantivy index generation before WARC replay")?;
    let active_generation = active_generation.trim();
    if active_generation.is_empty() {
        return Err(anyhow!("active Tantivy index generation is empty"));
    }
    let mut offset = checkpoint.as_ref().map(|c| c.offset).unwrap_or(0);

    if let Some(checkpoint) = checkpoint {
        let index_was_recreated = checkpoint.index_generation != active_generation;
        let archive_was_replaced_or_truncated = archive_len < checkpoint.archive_len;
        let prefix_changed = !archive_was_replaced_or_truncated
            && (offset > archive_len
                || warc_prefix_fingerprint(archive_path, offset)? != checkpoint.prefix_fingerprint);
        if index_was_recreated || archive_was_replaced_or_truncated || prefix_changed {
            warn!(
                index_was_recreated,
                archive_was_replaced_or_truncated,
                prefix_changed,
                "WARC replay checkpoint is stale; rebuilding index from archive start"
            );
            offset = 0;
        }
    }

    let (count, end_offset) = ingest_warc_from(&index, &fields, archive_path, offset)?;
    write_warc_checkpoint(data_dir, archive_path, end_offset)?;
    Ok(count)
}

fn ingest_warc_and_checkpoint(
    archive_path: &Path,
    data_dir: &Path,
) -> Result<usize> {
    let _maintenance_lock = lock_index_maintenance(data_dir)?;
    let (index, fields) = open_or_create_index_under_maintenance_lock(data_dir)?;
    let count = ingest_warc(&index, &fields, archive_path)?;
    let end_offset = fs::metadata(archive_path)?.len();
    write_warc_checkpoint(data_dir, archive_path, end_offset)?;
    Ok(count)
}

fn ingest_jsonl(index: &Index, fields: &Fields, input: &Path) -> Result<usize> {
    let file = File::open(input).with_context(|| format!("open {}", input.display()))?;
    let mut reader = BufReader::new(file);
    let mut line_buffer = Vec::with_capacity(64 * 1024);
    let mut writer: IndexWriter = index.writer(50_000_000).context("open index writer")?;
    let mut accepted = 0usize;
    let mut line_no = 0usize;

    while let Some(within_limit) = read_bounded_line(
        &mut reader,
        &mut line_buffer,
        MAX_JSONL_LINE_BYTES,
    ).with_context(|| format!("read line {}", line_no + 1))? {
        line_no += 1;
        if !within_limit {
            warn!(line = line_no, max_bytes = MAX_JSONL_LINE_BYTES, "skipping oversized JSONL line");
            continue;
        }
        if line_buffer.iter().all(u8::is_ascii_whitespace) { continue; }
        let doc: IngestDocument = serde_json::from_slice(&line_buffer)
            .with_context(|| format!("parse JSON on line {}", line_no))?;
        if doc.url.len() > MAX_URL_BYTES
            || doc.title.trim().is_empty()
            || doc.title.len() > MAX_TITLE_BYTES
            || doc.description.len() > MAX_DESCRIPTION_BYTES
            || doc.body.len() > MAX_BODY_BYTES
            || !doc.content_type.is_empty() && !matches!(doc.content_type.as_str(), "web" | "video")
        {
            warn!(line = line_no, "skipping document that exceeds ingestion limits or has an empty title");
            continue;
        }

        let (normalized_url, host) = match normalize_url(&doc.url) {
            Ok(value) => value,
            Err(error) => {
                warn!(line = line_no, %error, "skipping invalid document URL");
                continue;
            }
        };

        writer.delete_term(Term::from_field_text(fields.url, &normalized_url));
        let mut record = TantivyDocument::default();
        record.add_text(fields.title, &doc.title);
        record.add_text(fields.url, &normalized_url);
        record.add_text(fields.source_url, &normalized_url);
        record.add_text(fields.host, &host);
        // The description is already part of the ingestion contract. Include it
        // in the searchable body as well as the preview; otherwise description-only
        // documents appear in results only when some unrelated body text matches.
        let searchable_text = if doc.description.trim().is_empty() {
            truncate_utf8(&doc.body, MAX_BODY_BYTES).to_owned()
        } else {
            let mut combined = String::with_capacity(
                doc.description.len().saturating_add(doc.body.len()).min(MAX_BODY_BYTES),
            );
            combined.push_str(&doc.description);
            if !doc.body.is_empty() && combined.len() < MAX_BODY_BYTES {
                combined.push(' ');
                let remaining = MAX_BODY_BYTES.saturating_sub(combined.len());
                combined.push_str(truncate_utf8(&doc.body, remaining));
            }
            combined
        };
        record.add_text(fields.body, &searchable_text);
        // Keep enough of the combined searchable text for snippets to show
        // body matches even when a description is present, without storing the
        // full 1 MiB indexed body in the stored snippet field.
        record.add_text(
            fields.snippet,
            truncate_utf8(&searchable_text, MAX_SNIPPET_SOURCE_BYTES),
        );
        let content_type = if doc.content_type.is_empty() { "web" } else { &doc.content_type };
        record.add_text(fields.content_type, content_type);
        let fingerprint = content_fingerprint(&doc.title, &searchable_text, content_type);
        writer.delete_term(Term::from_field_text(fields.content_hash, &fingerprint));
        record.add_text(fields.content_hash, &fingerprint);
        if content_type == "web" { if let Some(signature) = content_simhash(&searchable_text) { record.add_text(fields.content_hash, &format!("simhash:{signature:016x}")); } }
        record.add_u64(fields.fetched_at, doc.fetched_at);
        writer.add_document(record).context("add document to index")?;
        accepted += 1;
    }

    writer.commit().context("commit index batch")?;
    Ok(accepted)
}


/// Ingest JSONL while holding the same maintenance lock used by WARC replay
/// and rebuild. Open the active index only after acquiring the lock, and keep
/// it until the Tantivy writer has committed, so rebuild cannot swap the index
/// underneath an in-flight JSONL writer.
fn ingest_jsonl_with_maintenance(data_dir: &Path, input: &Path) -> Result<usize> {
    let _maintenance_lock = lock_index_maintenance(data_dir)?;
    let (index, fields) = open_or_create_index_under_maintenance_lock(data_dir)?;
    ingest_jsonl(&index, &fields, input)
}

fn allow_peer_rate(
    rates: &mut std::collections::HashMap<String, std::collections::VecDeque<i64>>,
    key: String,
    now: i64,
    max_requests: usize,
) -> bool {
    const WINDOW_SECS: i64 = 60;
    const MAX_TRACKED_IDENTITIES: usize = 4_096;
    rates.retain(|_, events| {
        while events.front().is_some_and(|timestamp| now.saturating_sub(*timestamp) >= WINDOW_SECS) {
            events.pop_front();
        }
        !events.is_empty()
    });
    if !rates.contains_key(&key) && rates.len() >= MAX_TRACKED_IDENTITIES {
        return false;
    }
    let events = rates.entry(key).or_default();
    if events.len() >= max_requests {
        return false;
    }
    events.push_back(now);
    true
}

async fn peer_challenge(
    State(state): State<Arc<AppState>>,
    Json(request): Json<peer_auth::ChallengeRequest>,
) -> Result<Json<peer_auth::ChallengeResponse>, (StatusCode, String)> {
    let _permit = state.peer_challenge_slots.clone().try_acquire_owned()
        .map_err(|_| (StatusCode::SERVICE_UNAVAILABLE, "peer challenge capacity is temporarily exhausted".into()))?;
    let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH)
        .unwrap_or_default().as_secs().min(i64::MAX as u64) as i64;
    request.verify(now)
        .map_err(|error| (StatusCode::UNAUTHORIZED, error.to_string()))?;
    {
        let mut rates = state.peer_request_rates.lock().await;
        if !allow_peer_rate(&mut rates, format!("challenge:{}", request.requester_node_id), now, 10) {
            return Err((StatusCode::TOO_MANY_REQUESTS, "peer challenge rate limit exceeded; retry after one minute".into()));
        }
    }
    let response = peer_auth::ChallengeResponse::create(&state.node_identity, &request, now)
        .map_err(|error| (StatusCode::BAD_REQUEST, error.to_string()))?;
    Ok(Json(response))
}

fn accept_peer_search_nonce(
    seen: &mut std::collections::HashMap<String, i64>,
    nonce_key: String,
    now: i64,
) -> bool {
    const MAX_NONCES: usize = 4_096;
    const NONCE_TTL_SECS: i64 = 120;
    seen.retain(|_, accepted_at| now.saturating_sub(*accepted_at) <= NONCE_TTL_SECS);
    if seen.contains_key(&nonce_key) || seen.len() >= MAX_NONCES {
        return false;
    }
    seen.insert(nonce_key, now);
    true
}

async fn peer_search_handler(
    State(state): State<Arc<AppState>>,
    Json(request): Json<peer_search::SignedSearchRequest>,
) -> Result<Json<peer_search::SignedSearchResponse>, (StatusCode, String)> {
    let _permit = state.peer_search_slots.clone().try_acquire_owned()
        .map_err(|_| (StatusCode::SERVICE_UNAVAILABLE, "peer search capacity is temporarily exhausted".into()))?;
    let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH)
        .unwrap_or_default().as_secs().min(i64::MAX as u64) as i64;
    request.verify(&state.node_identity.node_id(), now)
        .map_err(|error| (StatusCode::UNAUTHORIZED, error.to_string()))?;
    {
        let mut rates = state.peer_request_rates.lock().await;
        if !allow_peer_rate(&mut rates, format!("search:{}", request.payload.requester_node_id), now, 20) {
            return Err((StatusCode::TOO_MANY_REQUESTS, "peer search rate limit exceeded; retry after one minute".into()));
        }
    }
    let nonce_key = format!("{}:{}", request.payload.requester_node_id, request.payload.nonce);
    {
        let mut seen = state.peer_search_nonces.lock().await;
        if !accept_peer_search_nonce(&mut seen, nonce_key, now) {
            return Err((StatusCode::UNAUTHORIZED, "peer search request nonce was replayed or capacity is exhausted".into()));
        }
    }

    let query = validate_query(&request.payload.query)
        .map_err(|message| (StatusCode::BAD_REQUEST, message))?;
    let worker_state = state.clone();
    let limit = usize::from(request.payload.limit).clamp(1, MAX_PAGE_SIZE);
    let permit = state.query_slots.clone().try_acquire_owned()
        .map_err(|_| (StatusCode::SERVICE_UNAVAILABLE, "local search capacity is temporarily exhausted".into()))?;
    let local = tokio::task::spawn_blocking(move || {
        search_sync(worker_state, query, 0, limit, None, permit)
    }).await
        .map_err(|error| (StatusCode::INTERNAL_SERVER_ERROR, format!("peer search worker failed: {error}")))?
        .map_err(|(status, message)| (status, message))?;

    let hits = local.results.into_iter().map(|hit| peer_search::SearchHit {
        title: hit.title,
        url: hit.url,
        domain: hit.domain,
        snippet: hit.snippet,
        // Keep v1 signed peer payloads compatible with older verifiers.
        alternate_sources: Vec::new(),
    }).collect();
    let response = peer_search::SignedSearchResponse::create(
        &state.node_identity, &request, hits, now,
    ).map_err(|error| (StatusCode::BAD_REQUEST, error.to_string()))?;
    Ok(Json(response))
}

async fn health() -> impl IntoResponse {
    (StatusCode::OK, Json(serde_json::json!({"status":"ok","service":"mobster-search"})))
}

async fn status(State(state): State<Arc<AppState>>) -> Result<Json<serde_json::Value>, (StatusCode, String)> {
    let data_dir = state.data_dir.clone();
    let index_documents = {
        let lock_wait_started = std::time::Instant::now();
        let _maintenance_lock = lock_index_maintenance_shared(&state.data_dir)
            .map_err(|error| (StatusCode::SERVICE_UNAVAILABLE, format!("index maintenance lock failed: {error}")))?;
        let _lock_timing = MaintenanceLockTiming {
            operation: "status",
            wait: lock_wait_started.elapsed(),
            acquired_at: std::time::Instant::now(),
        };
        refresh_index_snapshot_under_maintenance_lock(&state)
            .map_err(|error| (StatusCode::SERVICE_UNAVAILABLE, format!("index refresh failed: {error}")))?;
        let snapshot = state.index_state.read()
            .map_err(|_| (StatusCode::INTERNAL_SERVER_ERROR, "search index state lock is poisoned".into()))?;
        snapshot.reader.searcher().num_docs()
    };
    let details = tokio::task::spawn_blocking(move || -> Result<serde_json::Value> {
        let frontier_path = data_dir.join("frontier.sqlite");
        let (queued, leased, done, failed) = if frontier_path.exists() {
            frontier::Frontier::open(&frontier_path)?.counts()?
        } else {
            (0, 0, 0, 0)
        };
        let archive_path = data_dir.join("crawl.warc.gz");
        let archive_metadata = fs::metadata(&archive_path).ok();
        let archive_bytes = archive_metadata.as_ref().map(|metadata| metadata.len());
        let archive_modified_unix = archive_metadata.as_ref()
            .and_then(|metadata| metadata.modified().ok())
            .and_then(|modified| modified.duration_since(std::time::UNIX_EPOCH).ok())
            .map(|duration| duration.as_secs());
        let checkpoint_offset = read_warc_checkpoint(&data_dir)?
            .map(|checkpoint| checkpoint.offset)
            .unwrap_or(0);
        let checkpoint_ahead_of_archive = archive_bytes
            .is_some_and(|length| checkpoint_offset > length);
        let unindexed_archive_bytes = archive_bytes
            .map(|length| length.saturating_sub(checkpoint_offset));
        Ok(serde_json::json!({
            "crawler_frontier": {
                "queued": queued,
                "leased": leased,
                "done": done,
                "failed": failed
            },
            "index": {
                "documents": index_documents,
                "archive_bytes": archive_bytes,
                "archive_modified_unix": archive_modified_unix,
                "indexed_archive_offset": checkpoint_offset,
                "unindexed_archive_bytes": unindexed_archive_bytes,
                "checkpoint_ahead_of_archive": checkpoint_ahead_of_archive
            }
        }))
    }).await.map_err(|error| (StatusCode::INTERNAL_SERVER_ERROR, format!("status worker failed: {error}")))?
        .map_err(|error| (StatusCode::INTERNAL_SERVER_ERROR, error.to_string()))?;
    Ok(Json(details))
}

async fn search(
    State(state): State<Arc<AppState>>,
    Query(params): Query<SearchParams>,
) -> Result<Json<SearchResponse>, (StatusCode, String)> {
    let query = validate_query(&params.q)
        .map_err(|message| (StatusCode::BAD_REQUEST, message))?;

    let page = params.page.min(MAX_PAGE);
    let limit = params.limit.unwrap_or(DEFAULT_PAGE_SIZE).clamp(1, MAX_PAGE_SIZE);
    // Never let requests queue without a bound behind the blocking search pool.
    // When all four workers are occupied, fail fast so overload cannot turn into
    // an unbounded latency and memory problem.
    let permit = state.query_slots.clone().try_acquire_owned()
        .map_err(|_| (
            StatusCode::SERVICE_UNAVAILABLE,
            "search capacity is temporarily exhausted; retry shortly".into(),
        ))?;
    let federation_query = query.clone();
    let worker_state = state.clone();

    let kind = params.kind.as_deref().map(str::trim).filter(|value| !value.is_empty());
    if kind.is_some_and(|value| !matches!(value, "video" | "web" | "primary_video")) {
        return Err((StatusCode::BAD_REQUEST, "kind must be 'primary_video', 'video' or 'web'".into()));
    }
    let kind = kind.map(str::to_owned);
    // Federation v1 currently merges only the first page of general/web search.
    // Do not mix video-only requests or later local pages with peer page zero.
    let federation_enabled = page == 0 && !matches!(kind.as_deref(), Some("video" | "primary_video"));
    let result = tokio::task::spawn_blocking(move || {
        search_sync(worker_state, query, page, limit, kind, permit)
    }).await
        .map_err(|error| (StatusCode::INTERNAL_SERVER_ERROR, format!("search worker failed: {error}")))?;

    let mut local = result.map_err(|(status, message)| (status, message))?;
    let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH)
        .unwrap_or_default().as_secs().min(i64::MAX as u64) as i64;
    let trusted_peers = {
        let registry = state.peer_registry.lock().await;
        match registry.trusted_peers(now) {
            Ok(peers) => peers,
            Err(error) => { warn!(%error, "could not load trusted peer registry; serving local search only"); Vec::new() }
        }
    };
    if federation_enabled && !trusted_peers.is_empty() {
        let registry = match federation::PeerRegistry::new(trusted_peers.clone()) {
            Ok(registry) => registry,
            Err(error) => { warn!(%error, "trusted peer registry failed validation; serving local search only"); return Ok(Json(local)); }
        };
        let local_node_id = state.node_identity.node_id();
        let mut batches = vec![federation::PeerResults {
            node_id: local_node_id.clone(),
            results: local.results.iter().map(|hit| federation::PeerHit {
                title: hit.title.clone(), url: hit.url.clone(), domain: hit.domain.clone(), snippet: hit.snippet.clone(),
                alternate_sources: hit.alternate_sources.iter().map(|source| federation::AlternateSource {
                    title: source.title.clone(), url: source.url.clone(), domain: source.domain.clone(),
                }).collect(),
            }).collect(),
        }];
        let mut tasks = tokio::task::JoinSet::new();
        for peer in trusted_peers.iter().take(8).cloned() {
            // Bound outbound fan-out with the same small peer-work budget used
            // by inbound peer queries. A burst of local searches must not create
            // an unbounded number of concurrent HTTPS requests.
            let Ok(permit) = state.peer_search_slots.clone().try_acquire_owned() else {
                warn!("peer search capacity is exhausted; skipping remaining federation requests");
                break;
            };
            let identity = state.node_identity.clone();
            let query = federation_query.clone();
            let peer_id = peer.node_id.clone();
            let peer_limit = limit.min(MAX_PAGE_SIZE) as u8;
            tasks.spawn(async move {
                let _permit = permit;
                let result = peer_transport::query_peer(&peer, &identity, &query, peer_limit).await;
                (peer_id, result)
            });
        }
        let mut unavailable = Vec::new();
        while let Some(joined) = tasks.join_next().await {
            match joined {
                Ok((peer_id, Ok(response))) => batches.push(federation::PeerResults {
                    node_id: peer_id,
                    results: response.payload.results.into_iter().map(|hit| federation::PeerHit {
                        title: hit.title, url: hit.url, domain: hit.domain, snippet: hit.snippet,
                        alternate_sources: hit.alternate_sources.into_iter().map(|source| federation::AlternateSource {
                            title: source.title, url: source.url, domain: source.domain,
                        }).collect(),
                    }).collect(),
                }),
                Ok((peer_id, Err(error))) => {
                    warn!(peer = %peer_id, %error, "trusted search peer failed verification or query");
                    unavailable.push((peer_id, error.to_string()));
                }
                Err(error) => warn!(%error, "peer search task failed"),
            }
        }
        if !unavailable.is_empty() {
            let mut peer_store = state.peer_registry.lock().await;
            for (peer_id, reason) in unavailable { let _ = peer_store.mark_unavailable(&peer_id, &reason); }
        }
        let merged = federation::merge_ranked_results_with_local(&registry, &batches, &local_node_id, limit);
        local.results = merged.into_iter().map(|hit| SearchHit {
            title: hit.title, url: hit.url, domain: hit.domain, snippet: hit.snippet,
            content_type: "web".into(), video_description: None, thumbnail_url: None,
            duration: None, published_at: None,
            alternate_sources: hit.alternate_sources.into_iter().map(|source| AlternateSource {
                title: source.title, url: source.url, domain: source.domain,
            }).collect(),
            content_simhash: None, content_fingerprint: None,
        }).collect();
    }
    Ok(Json(local))
}

// CJK titles often have no spaces between words. Index bounded character
// grams in the existing body field without altering stored display metadata.
// ASCII-encoded terms survive Tantivy's default word tokenizer.
fn is_cjk(ch: char) -> bool {
    matches!(ch as u32, 0x3041..=0x309f | 0x30a1..=0x30ff | 0x3400..=0x4dbf |
        0x4e00..=0x9fff | 0xf900..=0xfaff | 0xac00..=0xd7a3 | 0x20000..=0x2fa1f)
}

fn cjk_term(a: char, b: Option<char>) -> String {
    match b {
        Some(b) => format!("mobstercjk{:06x}{:06x}", a as u32, b as u32),
        None => format!("mobstercjk{:06x}", a as u32),
    }
}

fn cjk_title_terms(title: &str) -> String {
    let mut terms = Vec::new();
    for run in title.split(|ch: char| !is_cjk(ch)).filter(|s| !s.is_empty()) {
        let chars: Vec<char> = run.chars().collect();
        terms.extend(chars.iter().map(|&ch| cjk_term(ch, None)));
        terms.extend(chars.windows(2).map(|w| cjk_term(w[0], Some(w[1]))));
    }
    terms.join(" ")
}

fn cjk_query_terms(query: &str) -> Option<Vec<String>> {
    // Limit the specialized query to short CJK-only phrases. Mixed-language
    // queries continue through the normal parser.
    if !query.chars().all(|ch| is_cjk(ch) || ch.is_whitespace()) ||
        query.chars().filter(|&ch| is_cjk(ch)).count() > 32 {
        return None;
    }
    let mut terms = Vec::new();
    for run in query.split_whitespace() {
        let chars: Vec<char> = run.chars().collect();
        if chars.len() == 1 { terms.push(cjk_term(chars[0], None)); }
        else { terms.extend(chars.windows(2).map(|w| cjk_term(w[0], Some(w[1])))); }
    }
    if terms.is_empty() { None } else { Some(terms) }
}

fn search_sync(
    state: Arc<AppState>,
    query: String,
    page: usize,
    limit: usize,
    kind: Option<String>,
    _permit: OwnedSemaphorePermit,
) -> Result<SearchResponse, (StatusCode, String)> {
    let lock_wait_started = std::time::Instant::now();
    let _maintenance_lock = lock_index_maintenance_shared(&state.data_dir)
        .map_err(|error| (StatusCode::SERVICE_UNAVAILABLE, format!("index maintenance lock failed: {error}")))?;
    let _lock_timing = MaintenanceLockTiming {
        operation: "search",
        wait: lock_wait_started.elapsed(),
        acquired_at: std::time::Instant::now(),
    };
    refresh_index_snapshot_under_maintenance_lock(&state)
        .map_err(|error| (StatusCode::SERVICE_UNAVAILABLE, format!("index refresh failed: {error}")))?;
    let snapshot = state.index_state.read()
        .map_err(|_| (StatusCode::INTERNAL_SERVER_ERROR, "search index state lock is poisoned".into()))?;
    let searcher = snapshot.reader.searcher();
    let mut parser = QueryParser::for_index(
        &snapshot.index,
        vec![state.fields.title, state.fields.body],
    );
    parser.set_field_boost(state.fields.title, 2.0);
    let parsed: Box<dyn tantivy::query::Query> = if kind.as_deref() == Some("primary_video") {
        if let Some(terms) = cjk_query_terms(&query) {
            use tantivy::query::{BooleanQuery, Occur, TermQuery, Query};
            use tantivy::schema::IndexRecordOption;
            let clauses = terms.iter().map(|term| {
                let q: Box<dyn Query> = Box::new(TermQuery::new(
                    Term::from_field_text(state.fields.body, term), IndexRecordOption::Basic));
                (Occur::Must, q)
            }).collect();
            Box::new(BooleanQuery::new(clauses))
        } else {
            parser.parse_query(&query)
                .map_err(|error| (StatusCode::BAD_REQUEST, format!("invalid query: {error}")))?
        }
    } else {
        parser.parse_query(&query)
            .map_err(|error| (StatusCode::BAD_REQUEST, format!("invalid query: {error}")))?
    };
    let final_query: Box<dyn tantivy::query::Query> = if let Some(kind) = kind.as_deref() {
        use tantivy::query::{BooleanQuery, Occur, TermQuery};
        use tantivy::schema::IndexRecordOption;
        let term=if kind=="primary_video" {
            Term::from_field_text(state.fields.content_hash,PRIMARY_VIDEO_MARKER)
        } else {
            Term::from_field_text(state.fields.content_type,kind)
        };
        Box::new(BooleanQuery::new(vec![
            (Occur::Must, parsed),
            (Occur::Must, Box::new(TermQuery::new(term,IndexRecordOption::Basic))),
        ]))
    } else {
        parsed
    };

    // Collect a bounded candidate window so host diversity is applied before
    // pagination. Every page therefore uses the same deterministic ordering.
    const MAX_CANDIDATES: usize = (MAX_PAGE + 1) * MAX_PAGE_SIZE + 1;
    let docs = searcher.search(final_query.as_ref(), &TopDocs::with_limit(MAX_CANDIDATES).order_by_score())
        .map_err(|error| (StatusCode::INTERNAL_SERVER_ERROR, error.to_string()))?;
    let candidate_pool_full = docs.len() == MAX_CANDIDATES;

    let now_unix = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH)
        .unwrap_or_default().as_secs();
    // Authority is an optional, conservative signal. Search remains available
    // if the crawl database is absent, stale, or temporarily unreadable.
    let publisher_authority = {
        let frontier_path = state.data_dir.join("frontier.sqlite");
        if frontier_path.is_file() {
            match frontier::Frontier::open(&frontier_path)
                .and_then(|frontier| frontier.top_host_centrality_scores(1_000))
            {
                Ok(rows) => {
                    let mut scores = std::collections::HashMap::<String, f32>::new();
                    for row in rows {
                        let fresh = row.computed_at > 0
                            && row.computed_at as u64 <= now_unix
                            && now_unix.saturating_sub(row.computed_at as u64) <= 7 * 24 * 60 * 60;
                        if !fresh || row.graph_edge_count == 0
                            || row.algorithm_version != "sampled-harmonic-v1"
                        {
                            continue;
                        }
                        let key = publisher_group_key(&row.host);
                        let score = row.score.clamp(0.0, 1.0) as f32;
                        scores.entry(key)
                            .and_modify(|current| *current = current.max(score))
                            .or_insert(score);
                    }
                    scores
                }
                Err(error) => {
                    warn!(%error, "publisher authority scores unavailable; using text relevance only");
                    std::collections::HashMap::new()
                }
            }
        } else {
            std::collections::HashMap::new()
        }
    };
    let mut candidates: Vec<(f32, SearchHit)> = Vec::with_capacity(docs.len());
    for (bm25_score, address) in docs {
        let doc: TantivyDocument = searcher.doc(address)
            .map_err(|error| (StatusCode::INTERNAL_SERVER_ERROR, error.to_string()))?;
        let title = doc.get_first(state.fields.title).and_then(|v| v.as_str()).unwrap_or("").to_owned();
        let url = doc.get_first(state.fields.url).and_then(|v| v.as_str()).unwrap_or("").to_owned();
        let domain = doc.get_first(state.fields.host).and_then(|v| v.as_str()).unwrap_or("").to_owned();
        let preview = doc.get_first(state.fields.snippet).and_then(|v| v.as_str()).unwrap_or("");
        let snippet = make_snippet(preview, &query);
        let content_type = doc.get_first(state.fields.content_type)
            .and_then(|v| v.as_str()).unwrap_or("web").to_owned();
        let video_description = doc.get_first(state.fields.video_description).and_then(|v| v.as_str()).map(str::to_owned);
        let thumbnail_url = doc.get_first(state.fields.thumbnail_url).and_then(|v| v.as_str()).map(str::to_owned);
        let duration = doc.get_first(state.fields.duration).and_then(|v| v.as_str()).map(str::to_owned);
        let published_at = doc.get_first(state.fields.published_at).and_then(|v| v.as_str()).map(str::to_owned);
        let hash_values = doc.get_all(state.fields.content_hash).filter_map(|value| value.as_str()).collect::<Vec<_>>();
        let content_simhash = hash_values.iter().find_map(|value| value.strip_prefix("simhash:"))
            .and_then(|value| u64::from_str_radix(value, 16).ok());
        let content_fingerprint = hash_values.iter().find(|value| value.len() == 64 && value.bytes().all(|byte| byte.is_ascii_hexdigit()))
            .map(|value| (*value).to_owned());
        let fetched_at = doc.get_first(state.fields.fetched_at).and_then(|value| value.as_u64()).unwrap_or(0);
        // Apply a small, bounded recency signal only when the index has a real
        // fetch timestamp. Old/imported records with timestamp 0 keep pure BM25.
        let freshness_multiplier = if fetched_at > 0 && fetched_at <= now_unix {
            let age_days = now_unix.saturating_sub(fetched_at) as f64 / 86_400.0;
            1.0 + 0.15 * (-age_days / 30.0).exp()
        } else {
            1.0
        };
        let title_multiplier = title_relevance_multiplier(&title, &query);
        let authority_multiplier = publisher_authority_multiplier(&domain, &publisher_authority);
        candidates.push((bm25_score * freshness_multiplier as f32 * title_multiplier * authority_multiplier, SearchHit {
            title, url, domain, snippet, content_type, video_description, thumbnail_url, duration, published_at,
            alternate_sources: Vec::new(), content_simhash, content_fingerprint,
        }));
    }

    candidates.sort_by(|left, right| {
        right.0.total_cmp(&left.0)
            .then_with(|| left.1.url.cmp(&right.1.url))
    });
    let candidates = suppress_near_duplicate_hits(candidates);
    let mut ordered = diversify_search_hits(candidates.into_iter().map(|(_, hit)| hit).collect());
    let offset = page.saturating_mul(limit);
    let end = offset.saturating_add(limit);
    let has_more = page < MAX_PAGE && (ordered.len() > end || candidate_pool_full);
    let start = offset.min(ordered.len());
    let stop = end.min(ordered.len());
    let results = ordered.drain(start..stop).collect();

    Ok(SearchResponse {
        query,
        page,
        has_more,
        results,
    })
}

/// Apply a small title relevance signal after BM25. Exact normalized query
/// phrases win over title token coverage; this is bounded so freshness cannot
/// overwhelm textual relevance and title matches cannot dominate BM25.
fn title_relevance_multiplier(title: &str, query: &str) -> f32 {
    fn terms(value: &str) -> Vec<String> {
        value.split(|ch: char| !ch.is_alphanumeric())
            .filter(|part| !part.is_empty())
            .map(str::to_lowercase)
            .collect()
    }

    let query_terms = terms(query);
    if query_terms.is_empty() { return 1.0; }
    let title_terms = terms(title);
    if title_terms.is_empty() { return 1.0; }

    if title_terms.windows(query_terms.len()).any(|window| window == query_terms.as_slice()) {
        return 1.20;
    }

    let matched = query_terms.iter()
        .filter(|term| title_terms.iter().any(|title_term| title_term == *term))
        .count();
    if matched == query_terms.len() {
        1.10
    } else if matched > 0 {
        1.0 + 0.03 * (matched as f32 / query_terms.len() as f32)
    } else {
        1.0
    }
}

/// Suppress near-identical pages that share a normalized title and have
/// highly overlapping word-shingle previews. This is intentionally conservative:
/// short snippets are not compared, and different titles are never collapsed.
/// Compute a 64-bit SimHash over normalized three-word shingles.
fn content_simhash(body: &str) -> Option<u64> {
    let words = body.split(|ch: char| !ch.is_alphanumeric())
        .filter(|word| !word.is_empty()).map(str::to_lowercase).collect::<Vec<_>>();
    if words.len() < 17 { return None; }
    let mut weights = [0i32; 64];
    for window in words.windows(3) {
        let digest = Sha256::digest(window.join(" ").as_bytes());
        let hash = u64::from_be_bytes(digest[..8].try_into().ok()?);
        for (bit, weight) in weights.iter_mut().enumerate() {
            if hash & (1u64 << bit) != 0 { *weight += 1; } else { *weight -= 1; }
        }
    }
    let mut signature = 0u64;
    for (bit, weight) in weights.iter().enumerate() {
        if *weight >= 0 { signature |= 1u64 << bit; }
    }
    Some(signature)
}

fn suppress_near_duplicate_hits(hits: Vec<(f32, SearchHit)>) -> Vec<(f32, SearchHit)> {
    use std::collections::HashSet;
    fn normalized_title(title: &str) -> String {
        title.split_whitespace().map(|part| part.trim_matches(|ch: char| !ch.is_alphanumeric()).to_lowercase())
            .filter(|part| !part.is_empty()).collect::<Vec<_>>().join(" ")
    }
    fn shingles(text: &str) -> HashSet<String> {
        let words = text.split(|ch: char| !ch.is_alphanumeric()).filter(|word| !word.is_empty())
            .map(str::to_lowercase).collect::<Vec<_>>();
        words.windows(3).map(|window| window.join(" ")).collect()
    }
    fn overlap(left: &HashSet<String>, right: &HashSet<String>) -> f32 {
        if left.is_empty() || right.is_empty() { return 0.0; }
        let common = left.intersection(right).count();
        common as f32 / (left.len() + right.len() - common) as f32
    }
    // Keep the best-ranked document as the cluster representative, but retain
    // each distinct publisher URL so users can choose the original or a mirror.
    let mut representatives: Vec<(String, HashSet<String>, Option<u64>, Option<String>, usize)> = Vec::new();
    let mut kept: Vec<(f32, SearchHit)> = Vec::with_capacity(hits.len());
    for (score, hit) in hits {
        let title_key = normalized_title(&hit.title);
        let preview_shingles = shingles(&hit.snippet);
        let enough_preview = preview_shingles.len() >= 15;
        let duplicate_index = if hit.content_type == "web" {
            representatives.iter().find_map(|(previous_title, previous_shingles, previous_simhash, previous_fingerprint, index)| {
                let exact_match = hit.content_fingerprint.is_some()
                    && hit.content_fingerprint == *previous_fingerprint;
                let similar = match (hit.content_simhash, *previous_simhash) {
                    (Some(current), Some(previous)) => {
                        let distance = (current ^ previous).count_ones();
                        if previous_title == &title_key { distance <= 5 } else { distance <= 3 }
                    }
                    _ if enough_preview => {
                        let similarity = overlap(previous_shingles, &preview_shingles);
                        if previous_title == &title_key { similarity >= 0.85 } else { similarity >= 0.92 }
                    }
                    _ => false,
                };
                (exact_match || similar).then_some(*index)
            })
        } else { None };

        if let Some(index) = duplicate_index {
            let primary = &mut kept[index].1;
            if primary.alternate_sources.len() < 10
                && hit.url != primary.url
                && !primary.alternate_sources.iter().any(|source| source.url == hit.url)
            {
                primary.alternate_sources.push(AlternateSource {
                    title: hit.title,
                    url: hit.url,
                    domain: hit.domain,
                });
            }
            continue;
        }

        if hit.content_type == "web"
            && (hit.content_fingerprint.is_some() || hit.content_simhash.is_some() || enough_preview)
        {
            representatives.push((title_key, preview_shingles, hit.content_simhash, hit.content_fingerprint.clone(), kept.len()));
        }
        kept.push((score, hit));
    }
    kept
}

/// Group subdomains under their registrable domain so one publisher cannot
/// occupy several first-pass slots through www, blog, docs, or other aliases.
/// Uses the Mozilla Public Suffix List via the same small MIT-licensed `psl`
/// crate used by the Spider crawler. IP literals and unknown suffixes safely
/// fall back to their normalized host instead of being merged together.
fn publisher_group_key(host: &str) -> String {
    let normalized = host.trim_end_matches('.').to_ascii_lowercase();
    if normalized.parse::<std::net::IpAddr>().is_ok() {
        return normalized;
    }
    psl::domain(normalized.as_bytes())
        .and_then(|domain| std::str::from_utf8(domain.as_bytes()).ok())
        .map(str::to_owned)
        .unwrap_or(normalized)
}

/// Apply a tiny publisher authority bonus without replacing text relevance.
/// The score is capped at +3%, and missing/stale publisher scores are neutral.
fn publisher_authority_multiplier(
    host: &str,
    authority_scores: &std::collections::HashMap<String, f32>,
) -> f32 {
    let key = publisher_group_key(host);
    let score = authority_scores.get(&key).copied().unwrap_or(0.0).clamp(0.0, 1.0);
    1.0 + 0.03 * score
}

fn diversify_search_hits(hits: Vec<SearchHit>) -> Vec<SearchHit> {
    let mut first_from_publisher = Vec::with_capacity(hits.len());
    let mut additional_from_publisher = Vec::new();
    let mut seen_publishers = std::collections::HashSet::new();
    for hit in hits {
        let host_key = if hit.domain.is_empty() {
            hit.url.clone()
        } else {
            publisher_group_key(&hit.domain)
        };
        if seen_publishers.insert(host_key) {
            first_from_publisher.push(hit);
        } else {
            additional_from_publisher.push(hit);
        }
    }
    first_from_publisher.extend(additional_from_publisher);
    first_from_publisher
}

fn make_snippet(body: &str, query: &str) -> String {
    let normalized = body.split_whitespace().collect::<Vec<_>>().join(" ");
    let chars = normalized.chars().collect::<Vec<_>>();
    if chars.len() <= 220 { return normalized; }

    // A result may match any term in a multi-term query. Anchor the excerpt
    // at the earliest matching term rather than assuming the first query token
    // is the one that caused this document to match.
    let needles = query
        .split(|ch: char| !ch.is_alphanumeric())
        .filter(|term| !term.is_empty())
        .filter(|term| !matches!(term.to_ascii_lowercase().as_str(), "and" | "or" | "not"))
        .map(str::to_lowercase)
        .collect::<Vec<_>>();
    // Search against each original UTF-8 boundary. Lowercasing can change
    // byte length for some Unicode characters, so a byte offset from the
    // lowercased copy must never be applied to the original string.
    let match_char = normalized.char_indices()
        .find(|(byte_index, _)| {
            let suffix = normalized[*byte_index..].to_lowercase();
            needles.iter().any(|needle| suffix.starts_with(needle))
        })
        .map(|(byte_index, _)| normalized[..byte_index].chars().count())
        .unwrap_or(0);
    let start = match_char.saturating_sub(70);
    let excerpt = chars.iter().skip(start).take(220).collect::<String>();
    let has_prefix = start > 0;
    let has_suffix = start + excerpt.chars().count() < chars.len();
    format!("{}{}{}", if has_prefix { "…" } else { "" }, excerpt, if has_suffix { "…" } else { "" })
}

fn validate_query(raw: &str) -> Result<String, String> {
    if raw.chars().count() > MAX_QUERY_CHARS {
        return Err(format!("query exceeds the {MAX_QUERY_CHARS}-character limit"));
    }
    if raw.trim().is_empty() {
        return Err("query must not be empty".into());
    }
    Ok(raw.to_owned())
}

fn seed_frontier_from_file(frontier: &mut frontier::Frontier, input: &Path) -> Result<usize> {
    seed_frontier_from_file_with_ack(frontier, input, None)
}

fn seed_frontier_from_file_with_ack(
    frontier: &mut frontier::Frontier, input: &Path, mut acknowledged: Option<&mut Vec<String>>,
) -> Result<usize> {
    const MAX_SEED_LINES: usize = 10_000;
    const PER_HOST_SEED_LIMIT: u32 = 1_000;
    let file = File::open(input).with_context(|| format!("open seed list {}", input.display()))?;
    let mut reader = BufReader::new(file);
    let mut buffer = Vec::with_capacity(512);
    let mut accepted = 0usize;
    let mut line_number = 0usize;
    let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH)
        .unwrap_or_default().as_secs().min(i64::MAX as u64) as i64;

    while let Some(within_limit) = read_bounded_line(&mut reader, &mut buffer, MAX_URL_BYTES)? {
        line_number += 1;
        if line_number > MAX_SEED_LINES {
            warn!(max_lines = MAX_SEED_LINES, "seed file line limit reached; remaining entries ignored");
            break;
        }
        if !within_limit {
            warn!(line = line_number, "oversized seed URL ignored");
            continue;
        }
        let Ok(raw) = std::str::from_utf8(&buffer) else {
            warn!(line = line_number, "non-UTF-8 seed URL ignored");
            continue;
        };
        let raw = raw.trim();
        if raw.is_empty() || raw.starts_with('#') { continue; }
        let (url, host) = match normalize_url(raw) {
            Ok(value) => value,
            Err(error) => {
                warn!(line = line_number, %error, "unsafe or invalid seed URL ignored");
                continue;
            }
        };
        if frontier.enqueue(&url, &host, 0, now, PER_HOST_SEED_LIMIT)? {
            accepted += 1;
        }
        if let Some(report) = acknowledged.as_mut() {
            if frontier.has_explicit_seed(&url, &host)? {
                report.push(raw.to_owned());
            }
        }
    }
    Ok(accepted)
}

/// Read the host column from a Common Crawl-style hosts.csv manifest.
/// This imports crawl seeds only; it does not trust external WARC offsets or fetch URLs.
fn seed_frontier_from_common_crawl_hosts(
    frontier: &mut frontier::Frontier,
    input: &Path,
) -> Result<usize> {
    const MAX_LINES: usize = 10_000;
    const PER_HOST_SEED_LIMIT: u32 = 1_000;
    let file = File::open(input)
        .with_context(|| format!("open Common Crawl host manifest {}", input.display()))?;
    let mut reader = BufReader::new(file);
    let mut buffer = Vec::with_capacity(512);
    let mut accepted = 0usize;
    let mut line_number = 0usize;
    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap_or_default().as_secs().min(i64::MAX as u64) as i64;

    while let Some(within_limit) = read_bounded_line(&mut reader, &mut buffer, 4 * 1024)? {
        line_number += 1;
        if line_number > MAX_LINES {
            warn!(max_lines = MAX_LINES, "Common Crawl host manifest line limit reached");
            break;
        }
        if !within_limit {
            warn!(line = line_number, "oversized Common Crawl manifest row ignored");
            continue;
        }
        let Ok(line) = std::str::from_utf8(&buffer) else {
            warn!(line = line_number, "non-UTF-8 Common Crawl manifest row ignored");
            continue;
        };
        let line = line.trim();
        if line.is_empty() { continue; }

        // Read only the first CSV cell, supporting quoted cells and doubled quotes.
        let first = if let Some(rest) = line.strip_prefix('"') {
            let mut value = String::new();
            let mut chars = rest.chars().peekable();
            let mut closed = false;
            while let Some(ch) = chars.next() {
                if ch == '"' {
                    if chars.peek() == Some(&'"') {
                        chars.next();
                        value.push('"');
                    } else {
                        closed = true;
                        break;
                    }
                } else {
                    value.push(ch);
                }
            }
            if !closed || chars.next().is_some_and(|ch| ch != ',') {
                warn!(line = line_number, "malformed quoted CSV host cell ignored");
                continue;
            }
            value
        } else {
            line.split(',').next().unwrap_or("").trim().to_owned()
        };
        let candidate = first.trim();
        if candidate.eq_ignore_ascii_case("host")
            || candidate.eq_ignore_ascii_case("url")
            || candidate.eq_ignore_ascii_case("domain")
        {
            continue;
        }
        if candidate.is_empty() { continue; }

        let seed = if candidate.starts_with("https://") || candidate.starts_with("http://") {
            candidate.to_owned()
        } else {
            format!("https://{candidate}/")
        };
        let (url, host) = match normalize_url(&seed) {
            Ok(value) => value,
            Err(error) => {
                warn!(line = line_number, %error, "unsafe Common Crawl host seed ignored");
                continue;
            }
        };
        if frontier.enqueue(&url, &host, 0, now, PER_HOST_SEED_LIMIT)? {
            accepted += 1;
        }
    }
    Ok(accepted)
}

async fn run_crawl_daemon(seed: &str, data_dir: &Path) -> Result<()> {
    let mut frontier = frontier::Frontier::open(&data_dir.join("frontier.sqlite"))?;
    let (normalized_url, host) = normalize_url(seed)?;
    let archive_path = data_dir.join("crawl.warc.gz");
    let mut last_recrawl = 0i64;
    // Recompute publisher authority periodically from the complete bounded
    // graph snapshot. Ranking failures must never stop the crawler.
    let mut last_host_rank = 0i64;
    const HOST_RANK_INTERVAL_SECONDS: i64 = 6 * 60 * 60;
    let (shutdown_tx, mut shutdown_rx) = tokio::sync::watch::channel(false);
    tokio::spawn(async move {
        if tokio::signal::ctrl_c().await.is_ok() {
            let _ = shutdown_tx.send(true);
        }
    });

    info!(seed = %normalized_url, "continuous crawler started; press Ctrl+C to stop after the current request");
    loop {
        if *shutdown_rx.borrow() {
            info!("continuous crawler stopped");
            break;
        }
        let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH)
            .unwrap_or_default().as_secs().min(i64::MAX as u64) as i64;
        frontier.enqueue(&normalized_url, &host, 0, now, 1_000)?;

        if now.saturating_sub(last_host_rank) >= HOST_RANK_INTERVAL_SECONDS {
            match host_rank::score_and_persist_frontier(&mut frontier, now) {
                Ok(Some(hosts)) => {
                    info!(hosts, "periodic publisher authority scores refreshed");
                }
                Ok(None) => {
                    warn!("host graph exceeds bounded centrality snapshot limits; previous scores retained");
                }
                Err(error) => {
                    warn!(%error, "publisher authority refresh failed; crawler will continue");
                }
            }
            last_host_rank = now;
        }

        // Periodically requeue old pages; the frontier bounds each recrawl batch.
        if now.saturating_sub(last_recrawl) >= 60 * 60 {
            let recrawled = frontier.requeue_stale_done(now, 7 * 24 * 60 * 60, 1_000)?;
            if recrawled > 0 {
                info!(recrawled, "stale pages queued for recrawl");
            }
            last_recrawl = now;
        }

        let mut processed = 0usize;
        let mut archived = 0usize;
        while processed < 50 {
            if *shutdown_rx.borrow() { break; }
            let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH)
                .unwrap_or_default().as_secs().min(i64::MAX as u64) as i64;
            let mut due = frontier.claim_due(now, 300, 1)?;
            let Some(mut job) = due.pop() else { break };
            processed += 1;
            match crawler::crawl_one(&mut frontier, &mut job, &archive_path).await? {
                crawler::CrawlOutcome::Archived { url, status_code, body_bytes, redirects, discovered_links } => {
                    archived += 1;
                    info!(%url, status_code, body_bytes, redirects, discovered_links, "page archived");
                }
                crawler::CrawlOutcome::NotModified { url } => {
                    info!(%url, "page unchanged; conditional recrawl completed");
                }
                crawler::CrawlOutcome::Disallowed { url } => {
                    info!(%url, "robots policy disallowed this URL");
                }
                crawler::CrawlOutcome::Rejected { url, reason } => {
                    info!(%url, reason, "crawl URL rejected by safety policy");
                }
                crawler::CrawlOutcome::Deferred { url, retry_at } => {
                    info!(%url, retry_at, "crawl deferred");
                }
            }
        }

        if archived > 0 && archive_path.is_file() {
            let indexed = ingest_warc_incremental(&archive_path, data_dir)?;
            info!(processed, archived, indexed, "new WARC records indexed");
            continue;
        }

        // Do not busy-loop when all queued work is delayed or the frontier is empty.
        tokio::select! {
            _ = shutdown_rx.changed() => {
                info!("continuous crawler stopped");
                break;
            }
            _ = tokio::time::sleep(std::time::Duration::from_secs(5)) => {}
        }
    }
    Ok(())
}

/// Export a bounded snapshot of independently indexed watch-page metadata.
 /// No external search request and no topic list: iterate the live index itself.
fn write_video_snapshot(output: &Path, records: &[serde_json::Value]) -> Result<()> {
    let payload = serde_json::json!({"version":1,"kind":"crawler_video_snapshot","admission":"primary-video-v1","records":records});
    // Match the serving importer's existing ten-MiB per-file limit.
    let encoded = serde_json::to_vec(&payload)?;
    if encoded.len() + 1 > 10 * 1024 * 1024 {
        return Err(anyhow!("video snapshot exceeds importer byte budget; use sharded export"));
    }
    let mut file = fs::OpenOptions::new().write(true).create_new(true).open(output)?;
    file.write_all(&encoded)?;
    file.write_all(b"\n")?;
    file.sync_all()?;
    Ok(())
}

fn export_video_snapshot(data_dir: &Path, output: &Path, sharded: bool) -> Result<usize> {
    const MAX_EXPORT: usize = 5_000;
    const SHARD_ROWS: usize = 500;
    const MAX_SHARDS: usize = 10_000;
    if sharded { fs::create_dir(output)?; }
    let mut total = 0usize;
    let mut shards = 0usize;
    let (index, fields) = open_or_create_index(data_dir)?;
    let _lock = lock_index_maintenance_shared(data_dir)?;
    let reader = index.reader()?;
    let searcher = reader.searcher();
    let mut records = Vec::new();
    let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH)
        .unwrap_or_default().as_secs();
    for (ordinal, segment) in searcher.segment_readers().iter().enumerate() {
        for id in segment.doc_ids_alive() {
            let doc: TantivyDocument = searcher.doc(tantivy::DocAddress::new(ordinal as u32, id))?;
            if doc.get_first(fields.content_type).and_then(|v| v.as_str()) != Some("video")
                || !doc.get_all(fields.content_hash).any(|v|v.as_str()==Some(PRIMARY_VIDEO_MARKER)) {
                continue;
            }
            let text = |field| doc.get_first(field).and_then(|v| v.as_str()).unwrap_or("").to_owned();
            let fetched = doc.get_first(fields.fetched_at).and_then(|v| v.as_u64()).unwrap_or(0);
            if fetched == 0 || fetched > now || now-fetched > 30*86400 { continue; }
            let url = text(fields.url);
            let source = text(fields.source_url);
            let title = text(fields.title);
            let thumbnail = text(fields.thumbnail_url);
            // Preserve fetched-page provenance rather than invent a publisher sitemap.
            if !url.starts_with("https://") || !source.starts_with("https://")
                || !thumbnail.starts_with("https://") || title.trim().is_empty() { continue; }
            if !sharded && records.len() >= MAX_EXPORT {
                return Err(anyhow!("snapshot exceeds 5000 records; use the local Tantivy node for larger indexes"));
            }
            // Carry only the existing publisher video description, never
            // arbitrary page body, navigation text or a generated summary.
            // Old index entries without this stored field remain compatible.
            let description = text(fields.video_description);
            records.push(serde_json::json!({
                "url":url,"fetchedUrl":source,"title":title,"thumbnail":thumbnail,
                "duration":text(fields.duration),"publishedAt":text(fields.published_at),
                "observedAt":fetched,
                "description":truncate_utf8(description.trim(), 1024)
            }));
            total += 1;
            if sharded && records.len() == SHARD_ROWS {
                if shards >= MAX_SHARDS { return Err(anyhow!("snapshot shard budget exceeded")); }
                write_video_snapshot(&output.join(format!("part-{shards:06}.json")), &records)?;
                shards += 1;
                records.clear();
            }
        }
    }
    if sharded {
        if !records.is_empty() {
            if shards >= MAX_SHARDS { return Err(anyhow!("snapshot shard budget exceeded")); }
            write_video_snapshot(&output.join(format!("part-{shards:06}.json")), &records)?;
            shards += 1;
        }
        // A manifest is published only after every shard has been synced.
        // Incomplete directories are deliberately not importable.
        let manifest = serde_json::json!({"version":1,"kind":"crawler_video_snapshot_manifest",
            "admission":"primary-video-v1","shards":shards,"records":total,"shardRows":SHARD_ROWS});
        let temp = output.join("manifest.tmp");
        let mut file = fs::OpenOptions::new().write(true).create_new(true).open(&temp)?;
        serde_json::to_writer(&mut file,&manifest)?;
        file.write_all(b"\n")?;
        file.sync_all()?;
        drop(file);
        fs::rename(temp,output.join("manifest.json"))?;
    } else {
        write_video_snapshot(output,&records)?;
    }
    Ok(total)
}

#[cfg(test)]
#[test]
fn primary_watch_admission_rejects_embedded_articles() {
    let html=r#"<meta property="og:type" content="video.episode"><meta property="og:title" content="Example episode"><meta property="og:image" content="https://example.org/thumb.jpg"><meta property="og:video" content="https://example.org/player/1">"#;
    let url="https://example.org/watch/one";
    let entries=extract_html_video_metadata_for_page(html,Some(url)).into_iter().map(|m|(url.to_owned(),m)).collect::<Vec<_>>();
    assert!(primary_video_page(html,url,&entries));
    assert!(!primary_video_page(html,"https://example.org/articles/one",&entries));
    assert!(!primary_video_page(&html.replace("video.episode","article"),url,&entries));
    assert!(!primary_video_page(html,"https://en.wikipedia.org/watch/one",&entries));
}


#[cfg(test)]
#[test]
fn primary_video_admission_handles_metadata_led_urls_and_rejects_profiles() {
    let html=r#"<meta property="og:type" content="video.other"><meta property="og:title" content="Ocean currents"><meta property="og:image" content="https://example.org/thumb.jpg"><meta property="og:video" content="https://example.org/player/1">"#;
    let nonstandard="https://example.org/programs/ocean-current";
    let entries=extract_html_video_metadata_for_page(html,Some(nonstandard)).into_iter()
        .map(|m|(nonstandard.to_owned(),m)).collect::<Vec<_>>();
    assert!(primary_video_page(html,nonstandard,&entries));
    let no_type=html.replace(r#"<meta property="og:type" content="video.other">"#,"");
    for url in ["https://example.org/sports/recruiting/player/id/1",
                "https://example.org/video/", "https://example.org/videos",
                nonstandard] {
        assert!(!primary_video_page(&no_type,url,&entries), "{url}");
    }
    assert!(primary_video_page(&no_type,"https://example.org/video/1",&entries));
    assert!(!primary_video_page(&format!("{html}<meta property=\"og:type\" content=\"profile\">"),nonstandard,&entries));
}

fn validate_bind(bind: SocketAddr) -> Result<()> {
    if !bind.ip().is_loopback() {
        return Err(anyhow!("public API binding is disabled until authentication, TLS, and abuse controls are implemented; use a loopback address"));
    }
    Ok(())
}
fn print_usage() {
    eprintln!("Mobster Search Node\n\nCommands:\n  init [data-dir]\n  ingest-jsonl <file.jsonl> [data-dir]\n  ingest-warc <file.warc.gz> [data-dir]\n  rebuild-index [data-dir] [archive.warc.gz]\n  rank-hosts [data-dir]\n  seed-file <file.txt> [data-dir]\n  common-crawl-hosts <hosts.csv> [data-dir]\n  common-crawl-import <records.csv> [data-dir] [max-records:1-1000]\n  peer-advertise <https-base-url> [data-dir] [operator-label] [ttl-seconds]\n  peer-sync <https-directory-url> [data-dir]\n  peer-import <advertisement.json> [data-dir]\n  peer-list [data-dir]\n  peer-approve <node-id> [data-dir]\n  peer-revoke <node-id> [data-dir]\n  snapshot-upload [data-dir]\n  snapshot-restore <node-id> [data-dir]\n  crawl-once <url> [data-dir]\n  crawl-run <seed-url-or-> <max-pages:1-1000> [data-dir] [max-seconds:0-86400] [seed-only]\n  export-video-snapshot <new.json> [data-dir]\n  export-video-snapshot-dir <new-directory> [data-dir]\n  crawl-daemon <seed-url> [data-dir]\n  serve [data-dir] [bind-address]\n\nJSONL fields: url, title, body, fetched_at (optional).");
}

#[tokio::main]
async fn main() -> Result<()> {
    tracing_subscriber::fmt()
        .with_env_filter(tracing_subscriber::EnvFilter::try_from_default_env().unwrap_or_else(|_| "info".into()))
        .with_target(false)
        .init();

    let args: Vec<String> = env::args().skip(1).collect();
    let command = args.first().map(String::as_str).unwrap_or("help");

    match command {
        "init" => {
            let data_dir = PathBuf::from(args.get(1).map(String::as_str).unwrap_or(DEFAULT_DATA_DIR));
            let (_index, _) = open_or_create_index(&data_dir)?;
            let identity = identity::NodeIdentity::load_or_create(&data_dir)?;
            info!(path = %data_dir.display(), node_id = %identity.node_id(), public_key = %identity.public_key_hex(), "search index and node identity initialized");
        }
        "rank-hosts" => {
            let data_dir = PathBuf::from(args.get(1).map(String::as_str).unwrap_or(DEFAULT_DATA_DIR));
            let mut frontier = frontier::Frontier::open(&data_dir.join("frontier.sqlite"))?;
            let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH)
                .unwrap_or_default().as_secs().min(i64::MAX as u64) as i64;
            match host_rank::score_and_persist_frontier(&mut frontier, now)? {
                Some(hosts) => info!(hosts, "publisher authority scores recomputed and persisted"),
                None => warn!("host graph exceeds bounded centrality snapshot limits; existing scores retained"),
            }
        }
        "ingest-jsonl" => {
            let input = args.get(1).ok_or_else(|| anyhow!("missing input JSONL path"))?;
            let data_dir = PathBuf::from(args.get(2).map(String::as_str).unwrap_or(DEFAULT_DATA_DIR));
            let count = ingest_jsonl_with_maintenance(&data_dir, Path::new(input))?;
            info!(documents = count, "ingestion committed");        }
        "ingest-warc" => {
            let input = args.get(1).ok_or_else(|| anyhow!("missing input WARC path"))?;
            let data_dir = PathBuf::from(args.get(2).map(String::as_str).unwrap_or(DEFAULT_DATA_DIR));
            let count = ingest_warc_and_checkpoint(Path::new(input), &data_dir)?;
            info!(documents = count, "WARC replay committed");
        }
        "rebuild-index" => {
            let data_dir = PathBuf::from(args.get(1).map(String::as_str).unwrap_or(DEFAULT_DATA_DIR));
            let archive_path = args.get(2).map(PathBuf::from)
                .unwrap_or_else(|| data_dir.join("crawl.warc.gz"));
            let (documents, backup) = rebuild_index_from_warc(&data_dir, &archive_path)?;
            if let Some(path) = backup {
                info!(documents, backup = %path.display(), "rebuilt index activated; previous index preserved");
            } else {
                info!(documents, "rebuilt index activated");
            }
        }
        "peer-advertise" => {
            let base_url = args.get(1).ok_or_else(|| anyhow!("missing public HTTPS peer base URL"))?;
            let data_dir = PathBuf::from(args.get(2).map(String::as_str).unwrap_or(DEFAULT_DATA_DIR));
            let operator_label = args.get(3).filter(|label| !label.trim().is_empty()).cloned();
            let ttl_seconds = args.get(4).map(String::as_str).unwrap_or("604800")
                .parse::<i64>().context("ttl-seconds must be a positive integer")?;
            if !(60..=30 * 24 * 60 * 60).contains(&ttl_seconds) {
                return Err(anyhow!("ttl-seconds must be between 60 and 2592000"));
            }
            let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH)
                .unwrap_or_default().as_secs().min(i64::MAX as u64) as i64;
            let identity = identity::NodeIdentity::load_or_create(&data_dir)?;
            let advertisement = advertisement::SignedAdvertisement::create(
                &identity,
                base_url,
                now,
                now.saturating_add(ttl_seconds),
                vec!["v1".into()],
                vec!["web-search".into()],
                operator_label,
            )?;
            println!("{}", serde_json::to_string_pretty(&advertisement)?);
        }
        "peer-sync" => {
            let directory_url = args.get(1).ok_or_else(|| anyhow!("missing HTTPS seed directory URL"))?;
            let data_dir = PathBuf::from(args.get(2).map(String::as_str).unwrap_or(DEFAULT_DATA_DIR));
            let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH)
                .unwrap_or_default().as_secs().min(i64::MAX as u64) as i64;
            let (accepted, rejected) = directory_client::sync_directory(
                directory_url, &data_dir.join("peers.sqlite"), now
            ).await?;
            info!(accepted, rejected,
                "directory sync finished; verified advertisements are candidates only, never auto-approved");
        }
        "peer-import" => {
            let input = args.get(1).ok_or_else(|| anyhow!("missing signed advertisement JSON path"))?;
            let data_dir = PathBuf::from(args.get(2).map(String::as_str).unwrap_or(DEFAULT_DATA_DIR));
            let metadata = fs::metadata(input).context("read advertisement file metadata")?;
            if metadata.len() > 16 * 1024 {
                return Err(anyhow!("advertisement file exceeds 16 KiB"));
            }
            let bytes = fs::read(input).context("read signed advertisement file")?;
            let advertisement: advertisement::SignedAdvertisement =
                serde_json::from_slice(&bytes).context("decode signed advertisement JSON")?;
            let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH)
                .unwrap_or_default().as_secs().min(i64::MAX as u64) as i64;
            let mut registry = peer_registry::PeerRegistryStore::open(&data_dir.join("peers.sqlite"))?;
            registry.register_candidate(&advertisement, now)?;
            info!(node_id = %advertisement.payload.node_id, endpoint = %advertisement.payload.base_url,
                "verified advertisement imported as candidate; it is not trusted yet");
        }
        "peer-list" => {
            let data_dir = PathBuf::from(args.get(1).map(String::as_str).unwrap_or(DEFAULT_DATA_DIR));
            let registry = peer_registry::PeerRegistryStore::open(&data_dir.join("peers.sqlite"))?;
            for peer in registry.list()? {
                println!("{}\t{}\t{}\texpires={}\t{}", peer.state, peer.node_id, peer.base_url,
                    peer.expires_at, peer.last_error.as_deref().unwrap_or(""));
            }
        }
        "peer-approve" => {
            let node_id = args.get(1).ok_or_else(|| anyhow!("missing peer node ID"))?;
            let data_dir = PathBuf::from(args.get(2).map(String::as_str).unwrap_or(DEFAULT_DATA_DIR));
            let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH)
                .unwrap_or_default().as_secs().min(i64::MAX as u64) as i64;
            let mut registry = peer_registry::PeerRegistryStore::open(&data_dir.join("peers.sqlite"))?;
            registry.approve(node_id, now)?;
            info!(%node_id, "peer explicitly approved and eligible for federated queries");
        }
        "snapshot-upload" => {
            let data_dir = PathBuf::from(args.get(1).map(String::as_str).unwrap_or(DEFAULT_DATA_DIR));
            snapshot::upload(&data_dir).await?;
            info!(path = %data_dir.display(), "checksummed private search-node snapshot uploaded");
        }
        "snapshot-restore" => {
            let node_id = args.get(1).ok_or_else(|| anyhow!("missing node ID for snapshot restore"))?;
            let data_dir = PathBuf::from(args.get(2).map(String::as_str).unwrap_or(DEFAULT_DATA_DIR));
            snapshot::restore_latest(&data_dir, node_id).await?;
            let archive_path = data_dir.join("crawl.warc.gz");
            if archive_path.is_file() {
                let (documents, backup) = rebuild_index_from_warc(&data_dir, &archive_path)?;
                info!(documents, backup = ?backup, "snapshot restored and search index rebuilt from durable WARC archive");
            } else {
                let _ = open_or_create_index(&data_dir)?;
                info!("snapshot restored without a WARC archive; created an empty search index");
            }
        }
        "peer-revoke" => {
            let node_id = args.get(1).ok_or_else(|| anyhow!("missing peer node ID"))?;
            let data_dir = PathBuf::from(args.get(2).map(String::as_str).unwrap_or(DEFAULT_DATA_DIR));
            let mut registry = peer_registry::PeerRegistryStore::open(&data_dir.join("peers.sqlite"))?;
            registry.revoke(node_id)?;
            info!(%node_id, "peer trust revoked locally");
        }
        "seed-file" => {
            let input = args.get(1).ok_or_else(|| anyhow!("missing seed file path"))?;
            let data_dir = PathBuf::from(args.get(2).map(String::as_str).unwrap_or(DEFAULT_DATA_DIR));
            let mut frontier = frontier::Frontier::open(&data_dir.join("frontier.sqlite"))?;
            let accepted = if let Some(report_path) = args.get(3) {
                let mut acknowledged = Vec::new();
                let count = seed_frontier_from_file_with_ack(&mut frontier, Path::new(input), Some(&mut acknowledged))?;
                // Caller supplies a fresh temporary file, never a live index file.
                let report = std::fs::OpenOptions::new().write(true).create_new(true).open(report_path)?;
                serde_json::to_writer(report, &acknowledged)?;
                count
            } else {
                seed_frontier_from_file(&mut frontier, Path::new(input))?
            };
            info!(accepted, "safe public URL seeds queued");
        }
        "common-crawl-hosts" => {
            let input = args.get(1).ok_or_else(|| anyhow!("missing Common Crawl hosts.csv path"))?;
            let data_dir = PathBuf::from(args.get(2).map(String::as_str).unwrap_or(DEFAULT_DATA_DIR));
            let mut frontier = frontier::Frontier::open(&data_dir.join("frontier.sqlite"))?;
            let accepted = seed_frontier_from_common_crawl_hosts(&mut frontier, Path::new(input))?;
            info!(accepted, "Common Crawl host seeds imported; WARC records are not downloaded by this command");
        }
        "common-crawl-import" => {
            let input = args.get(1).ok_or_else(|| anyhow!("missing Common Crawl records.csv path"))?;
            let data_dir = PathBuf::from(args.get(2).map(String::as_str).unwrap_or(DEFAULT_DATA_DIR));
            let max_records = args.get(3).map(String::as_str).unwrap_or("100")
                .parse::<usize>().context("max-records must be an integer")?;
            let report = common_crawl::import_records_csv(Path::new(input), &data_dir, max_records).await?;
            // Always reconcile the archive into Tantivy. A previous run may
            // have synced a WARC member and crashed before its SQLite import
            // checkpoint (or before indexing); an idempotent retry then reports
            // a duplicate rather than a new append, but that record still needs
            // to be replayed into the search index.
            let indexed = ingest_warc_incremental(&data_dir.join("crawl.warc.gz"), &data_dir)?;
            info!(imported=report.imported, indexed, skipped=report.skipped, failed=report.failed,
                resumed_after_line=report.resumed_after_line, complete=report.complete,
                "Common Crawl import batch finished");
            if report.failed > 0 {
                return Err(anyhow!("Common Crawl import stopped at a failed row; rerun the same command to resume"));
            }
        }

        "crawl-once" => {
            let seed = args.get(1).ok_or_else(|| anyhow!("missing seed URL"))?;
            let data_dir = PathBuf::from(args.get(2).map(String::as_str).unwrap_or(DEFAULT_DATA_DIR));
            let frontier_path = data_dir.join("frontier.sqlite");
            let mut frontier = frontier::Frontier::open(&frontier_path)?;
            let (normalized_url, host) = normalize_url(seed)?;
            let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH)
                .unwrap_or_default().as_secs().min(i64::MAX as u64) as i64;
            frontier.enqueue(&normalized_url, &host, 0, now, 1_000)?;
            let Some(mut job) = frontier.claim_url(&normalized_url, now, 300)? else {
                info!(url = %normalized_url, "no due crawl job; it may already be complete or delayed by origin policy");
                return Ok(());
            };
            let archive_path = data_dir.join("crawl.warc.gz");
            match crawler::crawl_one(&mut frontier, &mut job, &archive_path).await? {
                crawler::CrawlOutcome::Archived { url, status_code, body_bytes, redirects, discovered_links } => {
                    let indexed = ingest_warc_and_checkpoint(&archive_path, &data_dir)?;
                    info!(%url, status_code, body_bytes, redirects, discovered_links, indexed, "crawl response archived and replayed into search index");
                }
                crawler::CrawlOutcome::NotModified { url } => {
                    info!(%url, "page unchanged; conditional recrawl completed without downloading content");
                }
                crawler::CrawlOutcome::Disallowed { url } => {
                    info!(%url, "robots policy disallowed this URL");
                }
                crawler::CrawlOutcome::Rejected { url, reason } => {
                    info!(%url, reason, "crawl URL rejected by safety policy");
                }
                crawler::CrawlOutcome::Deferred { url, retry_at } => {
                    info!(%url, retry_at, "crawl deferred by origin or network policy");
                }
            }
        }
        "export-video-snapshot" | "export-video-snapshot-dir" => {
            let output = args.get(1).ok_or_else(|| anyhow!("missing output file"))?;
            let data_dir = PathBuf::from(args.get(2).map(String::as_str).unwrap_or(DEFAULT_DATA_DIR));
            let count = export_video_snapshot(&data_dir, Path::new(output), command == "export-video-snapshot-dir")?;
            info!(count, "independent crawler video snapshot exported");
        }
        "crawl-run" => {
            let seed = args.get(1).ok_or_else(|| anyhow!("missing seed URL (use - for existing frontier)"))?;
            let max_pages = args.get(2).ok_or_else(|| anyhow!("missing max-pages value"))?
                .parse::<usize>().context("max-pages must be an integer")?;
            if !(1..=1_000).contains(&max_pages) {
                return Err(anyhow!("max-pages must be between 1 and 1000"));
            }
            let data_dir = PathBuf::from(args.get(3).map(String::as_str).unwrap_or(DEFAULT_DATA_DIR));
            let max_seconds = args.get(4).map(|s| s.parse::<u64>()).transpose()
                .context("max-seconds must be an integer")?.unwrap_or(0);
            if max_seconds > 86_400 {
                return Err(anyhow!("max-seconds must be between 0 and 86400"));
            }
            let seed_only = match args.get(5).map(String::as_str) {
                None => false,
                Some("seed-only") => true,
                Some(_) => return Err(anyhow!("expected seed-only mode")),
            };
            let started = std::time::Instant::now();
            let mut frontier = frontier::Frontier::open(&data_dir.join("frontier.sqlite"))?;
            let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH)
                .unwrap_or_default().as_secs().min(i64::MAX as u64) as i64;
            if seed != "-" {
                let (normalized_url, host) = normalize_url(seed)?;
                frontier.enqueue(&normalized_url, &host, 0, now, 1_000)?;
            }
            // Revisit successfully fetched pages every seven days. The batch
            // cap prevents one CLI invocation from flooding the frontier.
            let recrawled = frontier.requeue_stale_done(now, 7 * 24 * 60 * 60, max_pages)?;
            info!(recrawled, "stale pages queued for freshness recrawl");

            let archive_path = data_dir.join("crawl.warc.gz");
            // Four in-flight jobs on independently leased hosts. SQLite owns
            // leases and origin schedules; WARC append remains lock-serialized.
            const WORKERS: usize = 4;
            let mut tasks = tokio::task::JoinSet::new();
            let (stop_tx, mut stop_rx) = tokio::sync::watch::channel(false);
            let signal_task = tokio::spawn(async move {
                if tokio::signal::ctrl_c().await.is_ok() { let _=stop_tx.send(true); }
            });
            let mut processed=0usize;
            let mut archived=0usize;
            let mut idle_seconds=0usize;
            let mut fatal: Option<anyhow::Error>=None;
            loop {
                let stopping = *stop_rx.borrow() || fatal.is_some()
                    || processed>=max_pages
                    || (max_seconds>0 && started.elapsed().as_secs()>=max_seconds);
                if !stopping && tasks.len()<WORKERS {
                    let now=std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH)
                        .unwrap_or_default().as_secs().min(i64::MAX as u64) as i64;
                    let slots=(WORKERS-tasks.len()).min(max_pages-processed);
                    match frontier.claim_due_through_depth(now,300,slots,if seed_only {Some(0)} else {None}) {
                        Ok(jobs) => {
                            if !jobs.is_empty() { idle_seconds=0; }
                            for mut job in jobs {
                                processed+=1;
                                let path=data_dir.join("frontier.sqlite");
                                let archive=archive_path.clone();
                                tasks.spawn(async move {
                                    let mut worker=frontier::Frontier::open(&path)?;
                                    crawler::crawl_one(&mut worker,&mut job,&archive).await
                                });
                            }
                        }
                        Err(error) => { fatal=Some(error); }
                    }
                }
                if !tasks.is_empty() {
                    match tasks.join_next().await {
                        Some(Ok(Ok(crawler::CrawlOutcome::Archived {url,status_code,body_bytes,redirects,discovered_links}))) => {
                            archived+=1;
                            info!(%url,status_code,body_bytes,redirects,discovered_links,"crawl page archived");
                        }
                        Some(Ok(Ok(crawler::CrawlOutcome::NotModified {url}))) => info!(%url,"page unchanged"),
                        Some(Ok(Ok(crawler::CrawlOutcome::Disallowed {url}))) => info!(%url,"robots policy disallowed this URL"),
                        Some(Ok(Ok(crawler::CrawlOutcome::Rejected {url,reason}))) => info!(%url,reason,"crawl URL rejected by safety policy"),
                        Some(Ok(Ok(crawler::CrawlOutcome::Deferred {url,retry_at}))) => info!(%url,retry_at,"crawl deferred by origin or network policy"),
                        Some(Ok(Err(error))) => {
                            warn!(%error,"crawl worker failed; draining before checkpoint");
                            if fatal.is_none() { fatal=Some(error); }
                        }
                        Some(Err(error)) => {
                            if fatal.is_none() { fatal=Some(error.into()); }
                        }
                        None => {}
                    }
                    continue;
                }
                if stopping || fatal.is_some() { break; }
                let (queued,_,_,_)=frontier.counts()?;
                if queued==0 || idle_seconds>=if seed_only {3} else {60} { break; }
                tokio::select! {
                    _=stop_rx.changed()=>{},
                    _=tokio::time::sleep(std::time::Duration::from_secs(1))=>{idle_seconds+=1;}
                }
            }
            signal_task.abort();
            // Resume at the last committed gzip member, including records
            // archived before an interrupted previous crawl. All workers
            // have drained before replay and checkpoint publication.
            let indexed=if archive_path.exists() {
                ingest_warc_incremental(&archive_path,&data_dir)?
            } else {0};
            if let Some(error)=fatal { return Err(error).context("crawl stopped after checkpoint"); }
            info!(processed, archived, indexed, elapsed_seconds = started.elapsed().as_secs(), seed_only, "bounded crawl run finished");
        }
        "crawl-daemon" => {
            let seed = args.get(1).ok_or_else(|| anyhow!("missing seed URL"))?;
            let data_dir = PathBuf::from(args.get(2).map(String::as_str).unwrap_or(DEFAULT_DATA_DIR));
            run_crawl_daemon(seed, &data_dir).await?;
        }
        "serve" => {
            let data_dir = PathBuf::from(args.get(1).map(String::as_str).unwrap_or(DEFAULT_DATA_DIR));
            let bind: SocketAddr = args.get(2).map(String::as_str).unwrap_or("127.0.0.1:8787").parse()
                .context("invalid bind address")?;
            validate_bind(bind)?;
            // On ephemeral hosts, restore the explicitly configured node snapshot
            // before opening the index or any SQLite state. Never guess an identity.
            let identity_path = data_dir.join("node-ed25519.key");
            let configured_node_id = match env::var("MOBSTER_SNAPSHOT_RESTORE_NODE_ID") {
                Ok(value) => Some(value),
                Err(env::VarError::NotPresent) => None,
                Err(error) => return Err(error).context("read MOBSTER_SNAPSHOT_RESTORE_NODE_ID"),
            };
            let restore_node_id = snapshot_restore_node_id(
                identity_path.is_file(),
                configured_node_id.as_deref(),
                persistent_identity_required()?,
            )?;
            let mut restored_snapshot = false;
            if let Some(configured_node_id) = restore_node_id.as_deref() {
                if identity_path.is_file() {
                    let existing = identity::NodeIdentity::load(&identity_path)?;
                    if existing.node_id() != configured_node_id {
                        return Err(anyhow!("MOBSTER_SNAPSHOT_RESTORE_NODE_ID does not match the local node identity"));
                    }
                } else {
                    info!(node_id = %configured_node_id, "local node identity missing; restoring configured durable snapshot");
                    snapshot::restore_latest(&data_dir, configured_node_id).await
                        .context("restore configured search-node snapshot before startup")?;
                    restored_snapshot = true;
                }
            }
            // Tantivy is intentionally not stored in object storage. Rebuild it
            // from the restored WARC before serving queries.
            if restored_snapshot {
                let archive_path = data_dir.join("crawl.warc.gz");
                if archive_path.is_file() {
                    let (count, _) = rebuild_index_from_warc(&data_dir, &archive_path)
                        .context("rebuild search index from restored WARC archive")?;
                    info!(count, "search index rebuilt from restored durable archive");
                }
            }
            let (index, fields) = open_or_create_index(&data_dir)?;
            let identity = identity::NodeIdentity::load_or_create(&data_dir)?;
            info!(node_id = %identity.node_id(), public_key = %identity.public_key_hex(), "search node identity ready");

            // Start peer-directory sync only after restore and node initialization.
            // Its immediate first tick may create peers.sqlite, which must not race
            // snapshot restore into an initially empty data directory.
            // Directory sync is optional and configured per node. Discovered
            // advertisements remain candidates; this never grants peer trust.
            if let Ok(directory_url) = env::var("MOBSTER_DIRECTORY_URL") {
                let directory_url = directory_url.trim().to_owned();
                if !directory_url.is_empty() {
                    let registry_path = data_dir.join("peers.sqlite");
                    tokio::spawn(async move {
                        let mut interval = tokio::time::interval(std::time::Duration::from_secs(15 * 60));
                        loop {
                            interval.tick().await;
                            let now = std::time::SystemTime::now()
                                .duration_since(std::time::UNIX_EPOCH)
                                .unwrap_or_default().as_secs().min(i64::MAX as u64) as i64;
                            match directory_client::sync_directory(&directory_url, &registry_path, now).await {
                                Ok((accepted, rejected)) => info!(accepted, rejected,
                                    "automatic directory sync completed; candidates are not trusted automatically"),
                                Err(error) => warn!(%error, "automatic directory sync failed; will retry"),
                            }
                        }
                    });
                    info!("automatic peer directory sync enabled (15-minute interval)");
                }
            }
            // Periodically publish immutable snapshots when private object storage
            // is fully configured. The first interval tick is immediate.
            if snapshot_storage::SnapshotStorage::from_env().is_ok() {
                let snapshot_dir = data_dir.clone();
                let interval_seconds = env::var("MOBSTER_SNAPSHOT_INTERVAL_SECS")
                    .ok()
                    .and_then(|value| value.parse::<u64>().ok())
                    .unwrap_or(6 * 60 * 60)
                    .clamp(5 * 60, 7 * 24 * 60 * 60);
                tokio::spawn(async move {
                    let mut interval = tokio::time::interval(std::time::Duration::from_secs(interval_seconds));
                    loop {
                        interval.tick().await;
                        match snapshot::upload(&snapshot_dir).await {
                            Ok(()) => info!("durable search-node snapshot uploaded"),
                            Err(error) => warn!(%error, "durable search-node snapshot failed; will retry at next interval"),
                        }
                    }
                });
                info!(interval_seconds, "automatic durable search-node snapshots enabled");
            } else {
                info!("automatic snapshots disabled; configure MOBSTER_STORAGE_* or AWS_* storage variables");
            }

            if let (Ok(directory_url), Ok(public_base_url)) = (
                env::var("MOBSTER_DIRECTORY_URL"),
                env::var("MOBSTER_PUBLIC_BASE_URL"),
            ) {
                let directory_url = directory_url.trim().to_owned();
                let public_base_url = public_base_url.trim().to_owned();
                if !directory_url.is_empty() && !public_base_url.is_empty() {
                    let publishing_identity = identity.clone();
                    tokio::spawn(async move {
                        let mut interval = tokio::time::interval(std::time::Duration::from_secs(24 * 60 * 60));
                        loop {
                            interval.tick().await;
                            let now = std::time::SystemTime::now()
                                .duration_since(std::time::UNIX_EPOCH)
                                .unwrap_or_default().as_secs().min(i64::MAX as u64) as i64;
                            let advertisement = match advertisement::SignedAdvertisement::create(
                                &publishing_identity,
                                &public_base_url,
                                now,
                                now.saturating_add(7 * 24 * 60 * 60),
                                vec!["v1".into()],
                                vec!["web-search".into()],
                                None,
                            ) {
                                Ok(advertisement) => advertisement,
                                Err(error) => {
                                    warn!(%error, "could not create signed directory advertisement");
                                    continue;
                                }
                            };
                            match directory_client::publish_advertisement(&directory_url, &advertisement, now).await {
                                Ok(()) => info!(node_id = %advertisement.payload.node_id,
                                    "signed node advertisement published to Mobster directory"),
                                Err(error) => warn!(%error, "directory advertisement publication failed; will retry"),
                            }
                        }
                    });
                    info!("automatic signed directory publication enabled (24-hour renewal)");
                } else {
                    warn!("directory publication requires non-empty MOBSTER_DIRECTORY_URL and MOBSTER_PUBLIC_BASE_URL");
                }
            }
            let reader = index.reader().context("open index reader")?;
            let generation = read_index_generation(&data_dir)?;
            let state = Arc::new(AppState {
                index_state: std::sync::RwLock::new(IndexSnapshot { index, reader, generation }),
                fields, data_dir: data_dir.clone(),
                query_slots: Arc::new(Semaphore::new(4)),
                node_identity: Arc::new(identity),
                peer_challenge_slots: Arc::new(Semaphore::new(8)),
                peer_search_slots: Arc::new(Semaphore::new(4)),
                peer_registry: Arc::new(tokio::sync::Mutex::new(peer_registry::PeerRegistryStore::open(&data_dir.join("peers.sqlite"))?)),
                peer_search_nonces: Arc::new(tokio::sync::Mutex::new(std::collections::HashMap::new())),
                peer_request_rates: Arc::new(tokio::sync::Mutex::new(std::collections::HashMap::new())),
            });
            let app = Router::new()
                .route("/healthz", get(health))
                .route("/status", get(status))
                .route("/v1/search", get(search))
                .route("/v1/peer/challenge", post(peer_challenge)
                    .layer(DefaultBodyLimit::max(peer_auth::max_challenge_body_bytes())))
                .route("/v1/peer/search", post(peer_search_handler)
                    .layer(DefaultBodyLimit::max(peer_search::max_message_bytes())))
                .with_state(state);
            let listener = TcpListener::bind(bind).await.context("bind search API")?;
            info!(%bind, "Mobster Search API listening");
            axum::serve(listener, app).await.context("serve search API")?;
        }
        _ => print_usage(),
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;



    #[test]
    fn search_navigation_is_not_a_watch_page() {
        for raw in ["https://example.org/search/videos/a?search_query=Beach",
                    "https://example.org/video/hashtags/Classicalworks",
                    "https://example.org/video/rs?page=3",
                    "https://example.org/video/rs/BGP?title_op=word"] {
            assert!(video_navigation_url(&Url::parse(raw).unwrap()));
        }
        assert!(!video_navigation_url(&Url::parse("https://example.org/watch?v=abc").unwrap()));
        assert!(!video_navigation_url(&Url::parse("https://example.org/sitemap.xml").unwrap()));
    }

    #[test]
    fn cjk_title_grams_match_inner_words_without_spaces() {
        let terms = cjk_title_terms("絶対！バターチキンカレー");
        let indexed: std::collections::HashSet<&str> = terms.split_whitespace().collect();
        let query = cjk_query_terms("カレー").unwrap();
        assert!(query.iter().all(|term| indexed.contains(term.as_str())));
        assert!(!cjk_query_terms("料理").unwrap().iter().all(|term| indexed.contains(term.as_str())));
        assert!(cjk_query_terms("butter chicken").is_none());
        assert!(cjk_query_terms("カレー recipe").is_none());
    }

    #[test]
    fn html_content_type_recognizes_html_and_xhtml_with_parameters() {
        assert!(is_html_content_type("text/html; charset=utf-8"));
        assert!(is_html_content_type("application/xhtml+xml; charset=UTF-8"));
        assert!(!is_html_content_type("application/xml"));
        assert!(!is_html_content_type("text/plain"));
    }

    #[test]
    fn content_encoding_requires_all_codings_to_be_identity() {
        assert!(content_encoding_is_identity(&[]));
        assert!(content_encoding_is_identity(&[(String::from("Content-Encoding"), String::from("identity"))]));
        assert!(content_encoding_is_identity(&[(String::from("content-encoding"), String::from(" identity, IDENTITY "))]));
        assert!(!content_encoding_is_identity(&[(String::from("Content-Encoding"), String::from("gzip"))]));
        assert!(!content_encoding_is_identity(&[
            (String::from("Content-Encoding"), String::from("identity")),
            (String::from("content-encoding"), String::from("gzip")),
        ]));
        assert!(!content_encoding_is_identity(&[(String::from("Content-Encoding"), String::from("identity,"))]));
    }

    #[test]
    fn content_type_requires_exactly_one_nonempty_header() {
        let single = vec![(String::from("Content-Type"), String::from("text/html"))];
        assert_eq!(unique_content_type(&single).as_deref(), Some("text/html"));
        assert_eq!(unique_content_type(&[]), None);
        let duplicate = vec![
            (String::from("Content-Type"), String::from("text/html")),
            (String::from("content-type"), String::from("text/plain")),
        ];
        assert_eq!(unique_content_type(&duplicate), None);
        let empty = vec![(String::from("Content-Type"), String::from("  "))];
        assert_eq!(unique_content_type(&empty), None);
    }

    #[test]
    fn plain_text_content_type_requires_an_exact_media_type() {
        assert!(is_plain_text_content_type("text/plain"));
        assert!(is_plain_text_content_type("text/plain; charset=utf-8"));
        assert!(is_plain_text_content_type(" TEXT/PLAIN ; charset=UTF-8"));
        for value in ["text/plainx", "text/plain-extra", "application/text/plain", "text/html"] {
            assert!(!is_plain_text_content_type(value), "{value}");
        }
    }

    #[test]
    fn xml_content_type_requires_a_real_xml_media_type() {
        for value in [
            "application/xml",
            "text/xml; charset=utf-8",
            "application/rss+xml",
            "application/atom+xml",
            "application/vnd.example.document+xml",
            "application/xhtml+xml",
        ] {
            assert!(is_xml_content_type(value), "{value}");
        }
        for value in [
            "application/notxml",
            "application/xml-dtd",
            "text/plain",
            "text/html",
            "rss+xml",
            "/rss+xml",
            "application/+xml",
            "application/rss+xml extra",
        ] {
            assert!(!is_xml_content_type(value), "{value}");
        }
    }

    #[tokio::test]
    async fn archived_web_page_is_indexed_and_returned_by_search() {
        let temp = tempfile::tempdir().unwrap();
        let data_dir = temp.path();
        let archive_path = data_dir.join("crawl.warc.gz");

        // Use the same archive writer as Common Crawl ingestion, but keep the
        // fixture deterministic and offline: no network calls or live CDX data.
        archive::append_response(
            &archive_path,
            "https://example.org/mobster-search-e2e",
            "HTTP/1.1 200 OK",
            &[
                ("Content-Type".into(), "text/html; charset=utf-8".into()),
            ],
            b"<!doctype html><html><head><title>Mobster Search Pipeline Fixture</title></head><body><h1>quartz-orchid discovery marker</h1><p>A deterministic archived page used to verify WARC replay into Tantivy.</p></body></html>",
        ).unwrap();

        let indexed = ingest_warc_and_checkpoint(&archive_path, data_dir).unwrap();
        assert_eq!(indexed, 1, "the archived HTML response should produce one indexed document");

        let state = test_app_state(data_dir);
        let permit = state.query_slots.clone().try_acquire_owned().unwrap();
        let response = search_sync(
            state,
            "quartz-orchid".to_owned(),
            0,
            10,
            Some("web".to_owned()),
            permit,
        ).unwrap();

        assert_eq!(response.results.len(), 1);
        assert_eq!(response.results[0].url, "https://example.org/mobster-search-e2e");
        assert!(response.results[0].title.contains("Mobster Search Pipeline Fixture"));
        assert!(response.results[0].snippet.contains("quartz-orchid"));
    }

    #[test]
    fn persistent_identity_policy_refuses_silent_replacement() {
        let error = snapshot_restore_node_id(false, None, true)
            .expect_err("missing persistent identity must fail closed");
        assert!(error.to_string().contains("refusing to generate a replacement identity"));
    }

    #[test]
    fn persistent_identity_policy_allows_configured_snapshot_restore() {
        assert_eq!(
            snapshot_restore_node_id(false, Some("  node-123  "), true).unwrap(),
            Some("node-123".to_owned())
        );
    }

    #[test]
    fn persistent_identity_policy_accepts_existing_local_identity() {
        assert_eq!(snapshot_restore_node_id(true, None, true).unwrap(), None);
    }

    #[test]
    fn local_development_keeps_first_run_identity_creation() {
        assert_eq!(snapshot_restore_node_id(false, None, false).unwrap(), None);
    }

    #[test]
    fn blank_restore_node_id_is_treated_as_unconfigured() {
        assert!(snapshot_restore_node_id(false, Some("   "), true).is_err());
    }

    fn test_app_state(data_dir: &Path) -> Arc<AppState> {
        let (index, fields) = open_or_create_index(data_dir).unwrap();
        let reader = index.reader().unwrap();
        let generation = read_index_generation(data_dir).unwrap();
        let identity = identity::NodeIdentity::load_or_create(data_dir).unwrap();
        Arc::new(AppState {
            index_state: std::sync::RwLock::new(IndexSnapshot { index, reader, generation }),
            fields,
            data_dir: data_dir.to_path_buf(),
            query_slots: Arc::new(Semaphore::new(4)),
            node_identity: Arc::new(identity),
            peer_challenge_slots: Arc::new(Semaphore::new(8)),
            peer_search_slots: Arc::new(Semaphore::new(4)),
            peer_registry: Arc::new(tokio::sync::Mutex::new(
                peer_registry::PeerRegistryStore::open(&data_dir.join("peers.sqlite")).unwrap()
            )),
            peer_search_nonces: Arc::new(tokio::sync::Mutex::new(std::collections::HashMap::new())),
            peer_request_rates: Arc::new(tokio::sync::Mutex::new(std::collections::HashMap::new())),
        })
    }

    #[tokio::test]
    async fn two_node_signed_challenge_search_approval_and_replay_flow() {
        let requester_dir = tempfile::tempdir().unwrap();
        let responder_dir = tempfile::tempdir().unwrap();
        let requester = test_app_state(requester_dir.path());
        let responder = test_app_state(responder_dir.path());
        let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH)
            .unwrap().as_secs() as i64;

        let advertisement = advertisement::SignedAdvertisement::create(
            &responder.node_identity,
            "https://node-b.example.org",
            now,
            now + 3_600,
            vec!["v1".into()],
            vec!["search".into()],
            Some("test responder".into()),
        ).unwrap();

        {
            let mut registry = requester.peer_registry.lock().await;
            registry.register_candidate(&advertisement, now).unwrap();
            assert!(registry.trusted_peers(now).unwrap().is_empty());
            registry.approve(&advertisement.payload.node_id, now).unwrap();
            let trusted = registry.trusted_peers(now).unwrap();
            assert_eq!(trusted.len(), 1);
            assert_eq!(trusted[0].public_key, responder.node_identity.public_key_hex());
        }

        let challenge = peer_auth::ChallengeRequest::create(&requester.node_identity, now).unwrap();
        let challenge_response = peer_challenge(
            State(responder.clone()),
            Json(challenge.clone()),
        ).await.unwrap().0;
        challenge_response.verify(
            &challenge,
            &responder.node_identity.node_id(),
            &responder.node_identity.public_key_hex(),
            now,
        ).unwrap();

        let request = peer_search::SignedSearchRequest::create(
            &requester.node_identity,
            &responder.node_identity.node_id(),
            "mobster",
            5,
            now,
        ).unwrap();
        let response = peer_search_handler(
            State(responder.clone()),
            Json(request.clone()),
        ).await.unwrap().0;
        response.verify(
            &request,
            &responder.node_identity.node_id(),
            &responder.node_identity.public_key_hex(),
            now,
        ).unwrap();

        // Simulate a failed peer, fresh signed advertisement, deliberate
        // re-approval, and then a permanent local revocation.
        {
            let mut registry = requester.peer_registry.lock().await;
            registry.mark_unavailable(&responder.node_identity.node_id(), "test outage").unwrap();
            assert!(registry.trusted_peers(now).unwrap().is_empty());
            registry.register_candidate(&advertisement, now).unwrap();
            assert!(registry.trusted_peers(now).unwrap().is_empty());
            assert_eq!(registry.list().unwrap()[0].state, "candidate");
            registry.approve(&responder.node_identity.node_id(), now).unwrap();
            assert_eq!(registry.trusted_peers(now).unwrap().len(), 1);
            registry.revoke(&responder.node_identity.node_id()).unwrap();
            assert!(registry.register_candidate(&advertisement, now).is_err());
            assert!(registry.trusted_peers(now).unwrap().is_empty());
        }

        let replay = peer_search_handler(State(responder), Json(request)).await;
        assert!(matches!(replay, Err((StatusCode::UNAUTHORIZED, _))));
    }

    #[test]
    fn peer_rate_limits_are_per_identity_bounded_and_windowed() {
        let mut rates = std::collections::HashMap::new();
        assert!(allow_peer_rate(&mut rates, "search:peer-a".into(), 1_000, 2));
        assert!(allow_peer_rate(&mut rates, "search:peer-a".into(), 1_001, 2));
        assert!(!allow_peer_rate(&mut rates, "search:peer-a".into(), 1_002, 2));
        assert!(allow_peer_rate(&mut rates, "search:peer-b".into(), 1_002, 2));
        assert!(allow_peer_rate(&mut rates, "search:peer-a".into(), 1_060, 2));
    }

    #[test]
    fn peer_search_nonce_cache_rejects_replay_and_expires_old_entries() {
        let mut seen = std::collections::HashMap::new();
        assert!(accept_peer_search_nonce(&mut seen, "peer:nonce".into(), 1_000));
        assert!(!accept_peer_search_nonce(&mut seen, "peer:nonce".into(), 1_001));
        assert!(accept_peer_search_nonce(&mut seen, "peer:nonce".into(), 1_121));
    }

    #[test]
    fn video_sitemap_extracts_safe_page_urls_and_video_metadata() {
        let xml = r#"<urlset xmlns:video="http://www.google.com/schemas/sitemap-video/1.1">
          <url><loc>https://example.org/watch/one</loc><video:video>
            <video:title>Public &amp; Useful Clip</video:title>
            <video:description>Searchable description</video:description>
            <video:thumbnail_loc>/thumbs/one.jpg</video:thumbnail_loc>
            <video:duration>125</video:duration>
            <video:publication_date>2026-12-01</video:publication_date>
            <video:content_loc>https://media.example.org/signed.mp4?token=secret</video:content_loc>
          </video:video>
          <video:video><video:title>Second Clip</video:title><video:thumbnail_loc>https://cdn.example.org/two.jpg</video:thumbnail_loc></video:video>
          </url>
          <url><loc>http://127.0.0.1/private</loc><video:video>
            <video:title>Unsafe page</video:title>
          </video:video></url>
        </urlset>"#;
        let entries = extract_video_sitemap_entries(xml);
        assert_eq!(entries.len(), 2);
        assert_eq!(entries[0].0, "https://example.org/watch/one");
        assert_eq!(entries[1].0, "https://example.org/watch/one");
        assert_eq!(entries[1].1.title.as_deref(), Some("Second Clip"));
        assert_eq!(entries[0].1.title.as_deref(), Some("Public & Useful Clip"));
        assert_eq!(entries[0].1.thumbnail_url.as_deref(), Some("https://example.org/thumbs/one.jpg"));
        assert_eq!(entries[0].1.duration.as_deref(), Some("125"));
        assert_eq!(entries[0].1.published_at.as_deref(), Some("2026-12-01"));
        assert!(!format!("{:?}", entries).contains("signed.mp4"));
    }

    #[test]
    fn publisher_grouping_uses_public_suffix_rules_and_safe_fallbacks() {
        assert_eq!(publisher_group_key("www.example.co.uk"), "example.co.uk");
        assert_eq!(publisher_group_key("docs.example.co.uk"), "example.co.uk");
        assert_eq!(publisher_group_key("a.blogspot.com"), "a.blogspot.com");
        assert_eq!(publisher_group_key("b.blogspot.com"), "b.blogspot.com");
        assert_eq!(publisher_group_key("192.0.2.10"), "192.0.2.10");
        assert_eq!(publisher_group_key("unknown.internal"), "unknown.internal");
    }

    #[test]
    fn publisher_authority_bonus_is_small_and_groups_subdomains() {
        let scores = std::collections::HashMap::from([
            ("example.co.uk".to_owned(), 1.0),
            ("other.example".to_owned(), 0.5),
        ]);
        assert!((publisher_authority_multiplier("www.example.co.uk", &scores) - 1.03).abs() < 0.0001);
        assert!((publisher_authority_multiplier("blog.example.co.uk", &scores) - 1.03).abs() < 0.0001);
        assert!((publisher_authority_multiplier("other.example", &scores) - 1.015).abs() < 0.0001);
        assert_eq!(publisher_authority_multiplier("unknown.example", &scores), 1.0);
    }

    #[test]
    fn search_publisher_diversity_preserves_rank_within_each_pass() {
        let make_hit = |domain: &str, title: &str| SearchHit {
            title: title.into(),
            url: format!("https://{domain}/{title}"),
            domain: domain.into(),
            snippet: String::new(),
            content_type: "web".into(),
            video_description: None,
            thumbnail_url: None,
            duration: None,
            published_at: None,
            alternate_sources: Vec::new(),
            content_simhash: None,
            content_fingerprint: None,
        };
        let ordered = diversify_search_hits(vec![
            make_hit("www.example.co.uk", "first"),
            make_hit("blog.example.co.uk", "second"),
            make_hit("other.example.org", "third"),
            make_hit("docs.example.co.uk", "fourth"),
        ]);
        assert_eq!(
            ordered.iter().map(|hit| hit.title.as_str()).collect::<Vec<_>>(),
            vec!["first", "third", "second", "fourth"]
        );
    }

    #[test]
    fn extracts_video_metadata_from_jsonld_and_open_graph_without_media_urls() {
        let jsonld = r#"<script type="application/ld+json">{"@type":"VideoObject","name":"Sample","description":"A useful description","thumbnailUrl":"https://cdn.example.org/thumb.jpg","contentUrl":"https://temporary.example.org/signed.mp4?token=secret","duration":"PT2M5S","uploadDate":"2026-11-20"}</script>"#;
        let metadata = extract_html_video_metadata(jsonld);
        assert_eq!(metadata.len(), 1);
        assert_eq!(metadata[0].title.as_deref(), Some("Sample"));
        assert_eq!(metadata[0].description.as_deref(), Some("A useful description"));
        assert_eq!(metadata[0].thumbnail_url.as_deref(), Some("https://cdn.example.org/thumb.jpg"));
        assert_eq!(metadata[0].duration.as_deref(), Some("PT2M5S"));
        assert_eq!(metadata[0].published_at.as_deref(), Some("2026-11-20"));
        assert!(!format!("{metadata:?}").contains("signed.mp4"));

        let open_graph = r#"<meta property="og:description" content="OG description"><meta property="og:image" content="https://cdn.example.org/poster.jpg"><meta property="video:duration" content="125"><meta property="article:published_time" content="2026-11-20T10:00:00Z">"#;
        let fallback = extract_html_video_metadata(open_graph);
        assert_eq!(fallback.len(), 1);
        assert_eq!(fallback[0].title, None);
        assert_eq!(fallback[0].description.as_deref(), Some("OG description"));
        let with_og_title = r#"<meta property="og:title" content="Social video title">"#;
        assert_eq!(extract_html_video_metadata(with_og_title)[0].title.as_deref(), Some("Social video title"));
        assert_eq!(fallback[0].thumbnail_url.as_deref(), Some("https://cdn.example.org/poster.jpg"));
        assert_eq!(fallback[0].duration.as_deref(), Some("125"));
        assert_eq!(fallback[0].published_at.as_deref(), Some("2026-11-20T10:00:00Z"));
    }

    #[test]
    fn extracts_multiple_distinct_videos_from_one_jsonld_graph() {
        let html = r#"<script type="application/ld+json">{"@graph":[
            {"@type":"VideoObject","name":"First clip","description":"First description","contentUrl":"https://media.example.org/first.mp4"},
            {"@type":"VideoObject","name":"Second clip","description":"Second description","embedUrl":"https://example.org/embed/second"}
        ]}</script>"#;
        let videos = extract_html_video_metadata(html);
        assert_eq!(videos.len(), 2);
        assert_eq!(videos[0].title.as_deref(), Some("First clip"));
        assert_eq!(videos[1].title.as_deref(), Some("Second clip"));
    }

    #[test]
    fn jsonld_video_detection_requires_a_real_video_object_with_source_metadata() {
        let valid = r#"<script type="application/ld+json">{"@context":"https://schema.org","@type":"VideoObject","name":"A clip","thumbnailUrl":"https://cdn.example.org/thumb.jpg"}</script>"#;
        assert!(html_has_video_metadata(valid));

        let schema_uri = r#"<script type="application/ld+json">{"@type":"https://schema.org/VideoObject","contentUrl":"https://cdn.example.org/clip.mp4"}</script>"#;
        assert!(html_has_video_metadata(schema_uri));

        let graph = r#"<script type="application/ld+json">{"@graph":[{"@type":"Article","name":"Story"},{"@type":"VideoObject","embedUrl":"https://example.org/embed/7"}]}</script>"#;
        assert!(html_has_video_metadata(graph));

        let misleading_text = r#"<p>VideoObject contentUrl are words in this article, not metadata.</p>"#;
        assert!(!html_has_video_metadata(misleading_text));

        let malformed = r#"<script type="application/ld+json">{"@type":"VideoObject","contentUrl": }</script>"#;
        assert!(!html_has_video_metadata(malformed));

        let unrelated_json = r#"<script type="application/json">{"@type":"VideoObject","contentUrl":"https://cdn.example.org/video.mp4"}</script>"#;
        assert!(!html_has_video_metadata(unrelated_json));
    }

    #[test]
    fn html_sitemap_links_extract_safe_publisher_declared_targets() {
        let html = r#"<html><head>
            <link rel="sitemap" type="application/xml" href="/sitemap.xml">
            <link rel="alternate sitemap" href="https://cdn.example.org/site-index.xml">
            <link rel="stylesheet" href="/styles.css">
            <link rel="sitemap" href="file:///etc/passwd">
            <link rel="sitemap" href="http://127.0.0.1/private">
        </head></html>"#;
        assert_eq!(
            extract_html_sitemap_links(html, "https://example.org/"),
            vec![
                "https://example.org/sitemap.xml",
                "https://cdn.example.org/site-index.xml"
            ]
        );
    }

    #[test]
    fn html_nofollow_suppresses_sitemap_discovery() {
        let html = r#"<meta name="robots" content="nofollow"><link rel="sitemap" href="/sitemap.xml">"#;
        assert!(extract_html_sitemap_links(html, "https://example.org/").is_empty());
    }

    #[test]
    fn canonical_link_resolves_relative_urls_and_strips_tracking_parameters() {
        let html = r#"<html><head><link rel="alternate canonical" href="/watch/42?lang=en&utm_source=feed"></head></html>"#;
        assert_eq!(
            extract_html_canonical_url(html, "https://example.org/duplicate/page"),
            Some("https://example.org/watch/42?lang=en".to_owned())
        );
    }

    #[test]
    fn canonical_link_ignores_unsafe_and_noncanonical_links() {
        let unsafe_html = r#"<link rel="canonical" href="http://127.0.0.1/private">"#;
        assert_eq!(extract_html_canonical_url(unsafe_html, "https://example.org/page"), None);
        let unrelated = r#"<link rel="stylesheet" href="/style.css">"#;
        assert_eq!(extract_html_canonical_url(unrelated, "https://example.org/page"), None);
    }

    #[test]
    fn existing_index_with_incompatible_schema_is_rejected() {
        let temp = tempfile::tempdir().unwrap();
        let index_dir = temp.path().join("index");
        std::fs::create_dir_all(&index_dir).unwrap();

        let mut builder = Schema::builder();
        builder.add_text_field("incompatible_field", TEXT | STORED);
        Index::create_in_dir(&index_dir, builder.build()).unwrap();

        let error = match open_or_create_index(temp.path()) {
            Ok(_) => panic!("incompatible index schema must be rejected"),
            Err(error) => error,
        };
        assert!(error.to_string().contains("schema does not match"));
    }

    #[test]
    fn public_api_bind_is_rejected() {
        assert!(validate_bind("127.0.0.1:8787".parse().unwrap()).is_ok());
        assert!(validate_bind("0.0.0.0:8787".parse().unwrap()).is_err());
    }

    #[test]
    fn rejects_non_http_schemes_and_credentials() {
        assert!(normalize_url("file:///etc/passwd").is_err());
        assert!(normalize_url("https://user:pass@example.com/").is_err());
    }

    #[test]
    fn rejects_private_hosts_and_nonstandard_ports_during_ingestion() {
        assert!(normalize_url("http://127.0.0.1/private").is_err());
        assert!(normalize_url("http://localhost/private").is_err());
        assert!(normalize_url("https://example.org:8443/").is_err());
        assert!(normalize_url("https://example.org/").is_ok());
    }

    #[test]
    fn strips_fragments_and_normalizes_host() {
        let (url, host) = normalize_url("https://Example.COM/path#section").unwrap();
        assert_eq!(url, "https://example.com/path");
        assert_eq!(host, "example.com");
    }

    #[test]
    fn seed_ack_reports_existing_explicit_seeds_but_not_unadmitted_rows() {
        let temp = tempfile::tempdir().unwrap();
        let input = temp.path().join("seeds.txt");
        fs::write(&input, "https://example.org/watch/one#fragment\nhttps://example.org/watch/two\nhttp://127.0.0.1/private\n").unwrap();
        let mut frontier = frontier::Frontier::open(&temp.path().join("frontier.sqlite")).unwrap();
        frontier.enqueue("https://example.org/watch/one", "example.org", 0, 1, 1000).unwrap();
        for n in 0..999 {
            frontier.enqueue(&format!("https://example.org/watch/existing-{n}"), "example.org", 0, 1, 1000).unwrap();
        }
        let mut acknowledged = Vec::new();
        assert_eq!(seed_frontier_from_file_with_ack(&mut frontier, &input, Some(&mut acknowledged)).unwrap(), 0);
        assert_eq!(acknowledged, vec!["https://example.org/watch/one#fragment".to_owned()]);
    }

    #[test]
    fn seed_file_queues_only_unique_safe_public_urls() {
        let temp = tempfile::tempdir().unwrap();
        let input = temp.path().join("seeds.txt");
        fs::write(
            &input,
            "# public crawl seeds\nhttps://example.org/videos\nhttps://example.org/videos\nhttp://127.0.0.1/private\nnot-a-url\nhttps://another.example/feed\n",
        ).unwrap();
        let mut frontier = frontier::Frontier::open(&temp.path().join("frontier.sqlite")).unwrap();
        assert_eq!(seed_frontier_from_file(&mut frontier, &input).unwrap(), 2);
        let (queued, _, _, _) = frontier.counts().unwrap();
        assert_eq!(queued, 2);
    }

    #[test]
    fn rebuild_index_uses_warc_and_preserves_previous_index() {
        let temp = tempfile::tempdir().unwrap();
        let data_dir = temp.path().join("data");
        let archive_path = data_dir.join("crawl.warc.gz");
        fs::create_dir_all(&data_dir).unwrap();

        let (old_index, old_fields) = open_or_create_index(&data_dir).unwrap();
        let old_input = data_dir.join("old.jsonl");
        fs::write(&old_input, r#"{"url":"https://example.org/old","title":"Old index entry","body":"oldindexmarker"}"#).unwrap();
        ingest_jsonl(&old_index, &old_fields, &old_input).unwrap();
        drop(old_fields);
        drop(old_index);

        archive::append_response(
            &archive_path, "https://example.org/new", "HTTP/1.1 200 OK",
            &[("Content-Type".into(), "text/html; charset=utf-8".into())],
            b"<title>Rebuilt entry</title><body>rebuiltindexmarker</body>",
        ).unwrap();

        let (count, backup) = rebuild_index_from_warc(&data_dir, &archive_path).unwrap();
        assert_eq!(count, 1);
        let backup = backup.expect("old index must be retained");
        assert!(backup.is_dir());
        assert!(backup.join("meta.json").is_file());

        let (new_index, new_fields) = open_or_create_index(&data_dir).unwrap();
        let reader = new_index.reader().unwrap();
        let searcher = reader.searcher();
        let parser = QueryParser::for_index(&new_index, vec![new_fields.title, new_fields.body]);
        assert_eq!(searcher.search(&parser.parse_query("rebuiltindexmarker").unwrap(), &TopDocs::with_limit(10).order_by_score()).unwrap().len(), 1);
        assert!(searcher.search(&parser.parse_query("oldindexmarker").unwrap(), &TopDocs::with_limit(10).order_by_score()).unwrap().is_empty());
    }

    #[test]
    fn rebuild_index_refuses_missing_archive_without_touching_active_index() {
        let temp = tempfile::tempdir().unwrap();
        let data_dir = temp.path().join("data");
        let (index, fields) = open_or_create_index(&data_dir).unwrap();
        drop(fields);
        drop(index);
        let active_meta = data_dir.join("index/meta.json");
        let before = fs::read(&active_meta).unwrap();
        assert!(rebuild_index_from_warc(&data_dir, &data_dir.join("missing.warc.gz")).is_err());
        assert_eq!(fs::read(active_meta).unwrap(), before);
    }

    #[test]
    fn incremental_warc_ingestion_indexes_only_records_after_checkpoint() {
        let temp = tempfile::tempdir().unwrap();
        let data_dir = temp.path().join("data");
        fs::create_dir_all(&data_dir).unwrap();
        let archive_path = data_dir.join("crawl.warc.gz");
        archive::append_response(
            &archive_path, "https://example.org/first", "HTTP/1.1 200 OK",
            &[("Content-Type".into(), "text/html; charset=utf-8".into())],
            b"<title>First page</title><body>incrementalfirstmarker</body>",
        ).unwrap();
        let (index, fields) = open_or_create_index(&data_dir).unwrap();
        assert_eq!(ingest_warc_incremental(&archive_path, &data_dir).unwrap(), 1);

        archive::append_response(
            &archive_path, "https://example.org/second", "HTTP/1.1 200 OK",
            &[("Content-Type".into(), "text/html; charset=utf-8".into())],
            b"<title>Second page</title><body>incrementalsecondmarker</body>",
        ).unwrap();
        assert_eq!(ingest_warc_incremental(&archive_path, &data_dir).unwrap(), 1);
        assert_eq!(ingest_warc_incremental(&archive_path, &data_dir).unwrap(), 0);

        let reader = index.reader().unwrap();
        let searcher = reader.searcher();
        let parser = QueryParser::for_index(&index, vec![fields.title, fields.body]);
        assert_eq!(searcher.search(&parser.parse_query("incrementalfirstmarker").unwrap(), &TopDocs::with_limit(10).order_by_score()).unwrap().len(), 1);
        assert_eq!(searcher.search(&parser.parse_query("incrementalsecondmarker").unwrap(), &TopDocs::with_limit(10).order_by_score()).unwrap().len(), 1);
        assert_eq!(
            read_warc_checkpoint(&data_dir).unwrap().unwrap().offset,
            fs::metadata(&archive_path).unwrap().len()
        );
    }

    #[test]
    fn deleted_tantivy_index_does_not_reuse_old_warc_checkpoint() {
        let temp = tempfile::tempdir().unwrap();
        let data_dir = temp.path().join("data");
        fs::create_dir_all(&data_dir).unwrap();
        let archive_path = data_dir.join("crawl.warc.gz");
        archive::append_response(
            &archive_path, "https://example.org/recovery", "HTTP/1.1 200 OK",
            &[("Content-Type".into(), "text/html; charset=utf-8".into())],
            b"<title>Recovery page</title><body>indexgenerationrecoverymarker</body>",
        ).unwrap();

        let (index, fields) = open_or_create_index(&data_dir).unwrap();
        assert_eq!(ingest_warc_incremental(&archive_path, &data_dir).unwrap(), 1);
        drop(fields);
        drop(index);

        fs::remove_dir_all(data_dir.join("index")).unwrap();
        let (rebuilt_index, rebuilt_fields) = open_or_create_index(&data_dir).unwrap();
        assert_eq!(ingest_warc_incremental(&archive_path, &data_dir).unwrap(), 1);

        let reader = rebuilt_index.reader().unwrap();
        let searcher = reader.searcher();
        let parser = QueryParser::for_index(&rebuilt_index, vec![rebuilt_fields.title, rebuilt_fields.body]);
        assert_eq!(
            searcher.search(&parser.parse_query("indexgenerationrecoverymarker").unwrap(), &TopDocs::with_limit(10).order_by_score()).unwrap().len(),
            1
        );
    }


    #[test]
    fn primary_snapshot_retains_bounded_video_description_without_page_body() {
        let temp = tempfile::tempdir().unwrap();
        let archive_path = temp.path().join("metadata.warc.gz");
        let data_dir = temp.path().join("data");
        let description = "海".repeat(400);
        let html = format!(r#"<html><head><meta property="og:type" content="video.other"><meta property="og:title" content="Ocean currents"><meta property="og:image" content="https://example.org/cover.jpg"><meta property="og:video" content="https://example.org/player/1"><meta property="og:description" content="{description}"></head><body>unrelated navigation text</body></html>"#);
        archive::append_response(&archive_path, "https://example.org/watch/one", "HTTP/1.1 200 OK",
            &[("Content-Type".into(), "text/html; charset=utf-8".into())], html.as_bytes()).unwrap();
        let (index, fields) = open_or_create_index(&data_dir).unwrap();
        assert_eq!(ingest_warc(&index, &fields, &archive_path).unwrap(), 1);
        drop(index);
        let output = temp.path().join("snapshot.json");
        assert_eq!(export_video_snapshot(&data_dir, &output, false).unwrap(), 1);
        let payload: serde_json::Value = serde_json::from_slice(&fs::read(output).unwrap()).unwrap();
        let record = &payload["records"][0];
        assert_eq!(record["description"].as_str(), Some(truncate_utf8(&description, 1024)));
        assert_eq!(record["title"].as_str(), Some("Ocean currents"));
        assert!(!record.to_string().contains("unrelated navigation text"));
    }

    #[test]
    fn warc_replay_indexes_html_and_is_idempotent() {
        let temp = tempfile::tempdir().unwrap();
        let archive_path = temp.path().join("pages.warc.gz");
        let data_dir = temp.path().join("data");
        archive::append_response(
            &archive_path,
            "https://example.org/searchable",
            "HTTP/1.1 200 OK",
            &[("Content-Type".into(), "text/html; charset=utf-8".into())],
            b"<html><head><title>WARC Replay Example</title></head><body>quartzneedle discovery content</body></html>",
        ).unwrap();

        let (index, fields) = open_or_create_index(&data_dir).unwrap();
        assert_eq!(ingest_warc(&index, &fields, &archive_path).unwrap(), 1);
        assert_eq!(ingest_warc(&index, &fields, &archive_path).unwrap(), 1);

        let reader = index.reader().unwrap();
        let searcher = reader.searcher();
        let parser = QueryParser::for_index(&index, vec![fields.title, fields.body]);
        let query = parser.parse_query("quartzneedle").unwrap();
        let hits = searcher.search(&query, &TopDocs::with_limit(10).order_by_score()).unwrap();
        assert_eq!(hits.len(), 1);
        let doc: TantivyDocument = searcher.doc(hits[0].1).unwrap();
        assert_eq!(doc.get_first(fields.title).and_then(|v| v.as_str()), Some("WARC Replay Example"));
    }

    #[test]
    fn warc_replay_removes_previous_canonical_url_when_publisher_changes_it() {
        let temp = tempfile::tempdir().unwrap();
        let archive_path = temp.path().join("canonical-change.warc.gz");
        let data_dir = temp.path().join("data");
        let fetched = "https://example.org/watch";
        archive::append_response(
            &archive_path, fetched, "HTTP/1.1 200 OK",
            &[("Content-Type".into(), "text/html; charset=utf-8".into())],
            br#"<link rel="canonical" href="https://example.org/old"><title>Old canonical</title><body>oldcanonicalneedle</body>"#,
        ).unwrap();
        archive::append_response(
            &archive_path, fetched, "HTTP/1.1 200 OK",
            &[("Content-Type".into(), "text/html; charset=utf-8".into())],
            br#"<link rel="canonical" href="https://example.org/new"><title>New canonical</title><body>newcanonicalneedle</body>"#,
        ).unwrap();

        let (index, fields) = open_or_create_index(&data_dir).unwrap();
        assert_eq!(ingest_warc(&index, &fields, &archive_path).unwrap(), 1);
        let reader = index.reader().unwrap();
        let searcher = reader.searcher();
        let parser = QueryParser::for_index(&index, vec![fields.title, fields.body]);
        assert!(searcher.search(&parser.parse_query("oldcanonicalneedle").unwrap(), &TopDocs::with_limit(10).order_by_score()).unwrap().is_empty());
        let hits = searcher.search(&parser.parse_query("newcanonicalneedle").unwrap(), &TopDocs::with_limit(10).order_by_score()).unwrap();
        assert_eq!(hits.len(), 1);
        let doc: TantivyDocument = searcher.doc(hits[0].1).unwrap();
        assert_eq!(doc.get_first(fields.url).and_then(|v| v.as_str()), Some("https://example.org/new"));
        assert_eq!(doc.get_first(fields.source_url).and_then(|v| v.as_str()), Some(fetched));
    }

    #[test]
    fn latest_noindex_response_removes_document_by_fetched_source_after_canonicalization() {
        let temp = tempfile::tempdir().unwrap();
        let archive_path = temp.path().join("canonical-noindex.warc.gz");
        let data_dir = temp.path().join("data");
        let fetched = "https://example.org/canonicalized";
        archive::append_response(
            &archive_path, fetched, "HTTP/1.1 200 OK",
            &[("Content-Type".into(), "text/html; charset=utf-8".into())],
            br#"<link rel="canonical" href="https://example.org/pretty"><title>Visible result</title><body>canonicalstaletoken</body>"#,
        ).unwrap();
        archive::append_response(
            &archive_path, fetched, "HTTP/1.1 200 OK",
            &[
                ("Content-Type".into(), "text/html; charset=utf-8".into()),
                ("X-Robots-Tag".into(), "noindex".into()),
            ],
            b"<title>Now noindex</title><body>canonicalstaletoken</body>",
        ).unwrap();

        let (index, fields) = open_or_create_index(&data_dir).unwrap();
        ingest_warc(&index, &fields, &archive_path).unwrap();
        let reader = index.reader().unwrap();
        let query = QueryParser::for_index(&index, vec![fields.title, fields.body])
            .parse_query("canonicalstaletoken").unwrap();
        assert!(reader.searcher().search(&query, &TopDocs::with_limit(10).order_by_score()).unwrap().is_empty());
    }

    #[test]
    fn warc_replay_indexes_each_jsonld_video_as_a_searchable_result() {
        let temp = tempfile::tempdir().unwrap();
        let archive_path = temp.path().join("multi-video.warc.gz");
        let data_dir = temp.path().join("data");
        let html = br#"<html><head><title>Channel page</title>
            <script type="application/ld+json">{"@graph":[
                {"@type":"VideoObject","name":"Quartz mountain film","description":"Distinctive firstclipdescription","thumbnailUrl":"https://cdn.example.org/first.jpg","contentUrl":"https://media.example.org/first.mp4","duration":"PT1M"},
                {"@type":"VideoObject","name":"Amber ocean film","description":"Distinctive secondclipdescription","thumbnailUrl":"https://cdn.example.org/second.jpg","contentUrl":"https://media.example.org/second.mp4","duration":"PT2M"}
            ]}</script></head><body>Channel landing page</body></html>"#;
        archive::append_response(
            &archive_path,
            "https://example.org/channel",
            "HTTP/1.1 200 OK",
            &[("Content-Type".into(), "text/html; charset=utf-8".into())],
            html,
        ).unwrap();

        let (index, fields) = open_or_create_index(&data_dir).unwrap();
        assert_eq!(ingest_warc(&index, &fields, &archive_path).unwrap(), 2);
        assert_eq!(ingest_warc(&index, &fields, &archive_path).unwrap(), 2);

        let reader = index.reader().unwrap();
        let searcher = reader.searcher();
        let parser = QueryParser::for_index(&index, vec![fields.title, fields.body]);
        let first = parser.parse_query("firstclipdescription").unwrap();
        let second = parser.parse_query("secondclipdescription").unwrap();
        let first_hits = searcher.search(&first, &TopDocs::with_limit(10).order_by_score()).unwrap();
        let second_hits = searcher.search(&second, &TopDocs::with_limit(10).order_by_score()).unwrap();
        assert_eq!(first_hits.len(), 1);
        assert_eq!(second_hits.len(), 1);

        let all_videos = parser.parse_query("film").unwrap();
        let hits = searcher.search(&all_videos, &TopDocs::with_limit(10).order_by_score()).unwrap();
        assert_eq!(hits.len(), 2);
        for (_, address) in hits {
            let document: TantivyDocument = searcher.doc(address).unwrap();
            assert_eq!(
                document.get_first(fields.url).and_then(|value| value.as_str()),
                Some("https://example.org/channel")
            );
            assert_eq!(
                document.get_first(fields.content_type).and_then(|value| value.as_str()),
                Some("video")
            );
        }
    }

    #[test]
    fn latest_noindex_or_non_success_warc_response_removes_stale_search_entry() {
        let temp = tempfile::tempdir().unwrap();
        let archive_path = temp.path().join("latest-response.warc.gz");
        let data_dir = temp.path().join("data");
        let url = "https://example.org/robots-change";

        archive::append_response(
            &archive_path, url, "HTTP/1.1 200 OK",
            &[("Content-Type".into(), "text/html; charset=utf-8".into())],
            b"<title>Old result</title><body>stalequartztoken</body>",
        ).unwrap();
        archive::append_response(
            &archive_path, url, "HTTP/1.1 200 OK",
            &[
                ("Content-Type".into(), "text/html; charset=utf-8".into()),
                ("X-Robots-Tag".into(), "noindex".into()),
            ],
            b"<title>Private page</title><body>stalequartztoken</body>",
        ).unwrap();

        let (index, fields) = open_or_create_index(&data_dir).unwrap();
        ingest_warc(&index, &fields, &archive_path).unwrap();
        let reader = index.reader().unwrap();
        let query = QueryParser::for_index(&index, vec![fields.title, fields.body])
            .parse_query("stalequartztoken").unwrap();
        assert!(reader.searcher().search(&query, &TopDocs::with_limit(10).order_by_score()).unwrap().is_empty());

        archive::append_response(
            &archive_path, url, "HTTP/1.1 200 OK",
            &[("Content-Type".into(), "text/html; charset=utf-8".into())],
            b"<title>Restored result</title><body>stalequartztoken</body>",
        ).unwrap();
        archive::append_response(
            &archive_path, url, "HTTP/1.1 404 Not Found",
            &[("Content-Type".into(), "text/html; charset=utf-8".into())],
            b"<title>Not found</title>",
        ).unwrap();
        ingest_warc(&index, &fields, &archive_path).unwrap();
        reader.reload().unwrap();
        assert!(reader.searcher().search(&query, &TopDocs::with_limit(10).order_by_score()).unwrap().is_empty());
    }

    #[test]
    fn jsonld_video_metadata_is_completed_from_open_graph_without_overwriting_video_fields() {
        let html = r#"
            <meta property="og:title" content="Shared page title">
            <meta property="og:description" content="Shared page description">
            <meta property="og:image" content="https://cdn.example.org/shared.jpg">
            <meta property="video:duration" content="PT9M">
            <meta property="article:published_time" content="2026-11-30">
            <script type="application/ld+json">
            {"@type":"VideoObject","name":"Publisher video title","contentUrl":"https://media.example.org/private.mp4","duration":"PT2M"}
            </script>
        "#;
        let videos = extract_html_video_metadata(html);
        assert_eq!(videos.len(), 1);
        let video = &videos[0];
        assert_eq!(video.title.as_deref(), Some("Publisher video title"));
        assert_eq!(video.description.as_deref(), Some("Shared page description"));        assert_eq!(video.thumbnail_url.as_deref(), Some("https://cdn.example.org/shared.jpg"));
        assert_eq!(video.duration.as_deref(), Some("PT2M"));
        assert_eq!(video.published_at.as_deref(), Some("2026-11-30"));
    }

    #[test]
    fn open_graph_metadata_is_used_when_jsonld_fields_are_missing() {
        let html = r#"
            <meta property="og:title" content="Fallback title">
            <meta property="og:description" content="Fallback description">
            <script type="application/ld+json">
            {"@type":"VideoObject","contentUrl":"https://media.example.org/clip.mp4"}
            </script>
        "#;
        let videos = extract_html_video_metadata(html);
        assert_eq!(videos.len(), 1);
        assert_eq!(videos[0].title.as_deref(), Some("Fallback title"));
        assert_eq!(videos[0].description.as_deref(), Some("Fallback description"));
    }

    #[test]
    fn jsonld_thumbnail_skips_unsafe_candidates_and_uses_next_valid_url() {
        let html = r#"
            <script type="application/ld+json">
            {"@type":"VideoObject","contentUrl":"https://media.example.org/clip.mp4",
             "thumbnailUrl":["http://127.0.0.1/private.jpg","https://cdn.example.org/valid.jpg"]}
            </script>
        "#;
        let videos = extract_html_video_metadata_for_page(html, Some("https://example.org/watch/clip"));
        assert_eq!(videos.len(), 1);
        assert_eq!(videos[0].thumbnail_url.as_deref(), Some("https://cdn.example.org/valid.jpg"));
    }

    #[test]
    fn jsonld_relative_thumbnail_url_resolves_against_source_page() {
        let html = r#"
            <script type="application/ld+json">
            {"@type":"VideoObject","contentUrl":"https://media.example.org/clip.mp4",
             "thumbnailUrl":["/images/clip-poster.jpg"]}
            </script>
        "#;
        let videos = extract_html_video_metadata_for_page(html, Some("https://example.org/watch/clip"));
        assert_eq!(videos[0].thumbnail_url.as_deref(), Some("https://example.org/images/clip-poster.jpg"));
    }

    #[test]
    fn native_video_poster_is_used_as_thumbnail_without_indexing_media_source() {
        let html = r#"
            <title>Native player page</title>
            <video src="https://media.example.org/temporary-stream.mp4"
                   poster="https://cdn.example.org/poster.jpg"></video>
        "#;
        let videos = extract_html_video_metadata(html);
        assert_eq!(videos.len(), 1);
        assert_eq!(videos[0].title.as_deref(), None);
        assert_eq!(videos[0].thumbnail_url.as_deref(), Some("https://cdn.example.org/poster.jpg"));
        assert!(!format!("{:?}", videos).contains("temporary-stream"));
    }

    #[test]
    fn repeated_native_video_posters_are_deduplicated() {
        let html = r#"
            <video poster="https://cdn.example.org/shared-poster.jpg"></video>
            <video poster="https://cdn.example.org/shared-poster.jpg"></video>
            <video poster="https://cdn.example.org/second-poster.jpg"></video>
        "#;
        let videos = extract_html_video_metadata(html);
        assert_eq!(videos.len(), 2);
        assert_eq!(videos[0].thumbnail_url.as_deref(), Some("https://cdn.example.org/shared-poster.jpg"));
        assert_eq!(videos[1].thumbnail_url.as_deref(), Some("https://cdn.example.org/second-poster.jpg"));
    }

    #[test]
    fn unsafe_native_video_poster_does_not_create_duplicate_fallback_records() {
        let html = r#"
            <meta property="og:image" content="https://cdn.example.org/site-share.jpg">
            <video poster="http://127.0.0.1/private.jpg"></video>
            <video poster="javascript:alert(1)"></video>
        "#;
        let videos = extract_html_video_metadata(html);
        assert_eq!(videos.len(), 1);
        assert_eq!(videos[0].thumbnail_url.as_deref(), Some("https://cdn.example.org/site-share.jpg"));
    }

    #[test]
    fn repeated_jsonld_video_identity_is_deduplicated_across_scripts() {
        let html = r#"
            <script type="application/ld+json">
                {"@type":"VideoObject","@id":"https://example.org/watch/one#video",
                 "contentUrl":"https://media.example.org/one.mp4",
                 "name":"Same clip","description":"Same description"}
            </script>
            <script type="application/ld+json">
                {"@type":"VideoObject","@id":"https://example.org/watch/one#video",
                 "contentUrl":"https://media.example.org/one.mp4",
                 "name":"Same clip","description":"Same description"}
            </script>
        "#;
        let videos = extract_html_video_metadata_for_page(html, Some("https://example.org/watch/one"));
        assert_eq!(videos.len(), 1);
        assert_eq!(videos[0].title.as_deref(), Some("Same clip"));
    }

    #[test]
    fn jsonld_videos_with_distinct_identities_are_not_merged() {
        let html = r#"
            <script type="application/ld+json">
                {"@graph":[
                    {"@type":"VideoObject","@id":"https://example.org/watch/one#video",
                     "contentUrl":"https://media.example.org/one.mp4",
                     "name":"Same clip","description":"Same description"},
                    {"@type":"VideoObject","@id":"https://example.org/watch/two#video",
                     "contentUrl":"https://media.example.org/two.mp4",
                     "name":"Same clip","description":"Same description"}
                ]}
            </script>
        "#;
        let videos = extract_html_video_metadata_for_page(html, Some("https://example.org/channel"));
        assert_eq!(videos.len(), 2);
    }

    #[test]
    fn jsonld_video_identity_can_use_url_when_id_is_not_a_public_url() {
        let html = r#"
            <script type="application/ld+json">
                {"@type":"VideoObject","@id":"urn:video:one",
                 "url":"/watch/one","contentUrl":"https://media.example.org/one.mp4",
                 "name":"One"}
            </script>
            <script type="application/ld+json">
                {"@type":"VideoObject","@id":"urn:video:one",
                 "url":"https://example.org/watch/one","contentUrl":"https://media.example.org/one.mp4",
                 "name":"One"}
            </script>
        "#;
        let videos = extract_html_video_metadata_for_page(html, Some("https://example.org/channel"));
        assert_eq!(videos.len(), 1);
    }

    #[test]
    fn native_video_poster_takes_precedence_over_generic_open_graph_image() {
        let html = r#"
            <meta property="og:image" content="https://cdn.example.org/site-share.jpg">
            <video src="https://media.example.org/clip.mp4"
                   poster="https://cdn.example.org/actual-video-poster.jpg"></video>
        "#;
        let videos = extract_html_video_metadata(html);
        assert_eq!(videos.len(), 1);
        assert_eq!(videos[0].thumbnail_url.as_deref(), Some("https://cdn.example.org/actual-video-poster.jpg"));
    }

    #[test]
    fn native_video_relative_poster_is_resolved_against_source_page() {
        let html = r#"<video src="https://media.example.org/clip.mp4" poster="/images/poster.jpg"></video>"#;
        let videos = extract_html_video_metadata_for_page(html, Some("https://example.org/watch/clip"));
        assert_eq!(videos[0].thumbnail_url.as_deref(), Some("https://example.org/images/poster.jpg"));
    }

    #[test]
    fn native_video_protocol_relative_poster_uses_source_page_scheme() {
        let html = r#"<video src="https://media.example.org/clip.mp4" poster="//cdn.example.org/poster.jpg"></video>"#;
        let videos = extract_html_video_metadata_for_page(html, Some("https://example.org/watch/clip"));
        assert_eq!(videos[0].thumbnail_url.as_deref(), Some("https://cdn.example.org/poster.jpg"));
    }

    #[test]
    fn native_video_poster_resolution_rejects_private_ip_targets() {
        let html = r#"<video src="https://media.example.org/clip.mp4" poster="http://127.0.0.1/internal.jpg"></video>"#;
        let videos = extract_html_video_metadata_for_page(html, Some("https://example.org/watch/clip"));
        assert_eq!(videos[0].thumbnail_url, None);
    }

    #[test]
    fn native_video_poster_rejects_unsafe_or_non_http_urls() {
        let html = r#"<video src="https://media.example.org/clip.mp4" poster="javascript:alert(1)"></video>"#;
        let videos = extract_html_video_metadata(html);
        assert_eq!(videos.len(), 1);
        assert_eq!(videos[0].thumbnail_url, None);
    }

    #[test]
    fn video_page_detection_uses_public_metadata_without_storing_stream_urls() {
        assert!(html_has_video_metadata(r#"<meta property="og:video:secure_url" content="https://cdn.example/video.mp4">"#));
        assert!(html_has_video_metadata(r#"<video controls><source src="https://cdn.example/video.webm"></video>"#));
        assert!(html_has_video_metadata(r#"<script type="application/ld+json">{"@type":"VideoObject","contentUrl":"https://cdn.example/video.mp4"}</script>"#));
        assert!(html_has_video_metadata(r#"<iframe src="https://www.youtube.com/embed/abc123"></iframe>"#));        assert!(!html_has_video_metadata(r#"<meta property="og:title" content="A normal article"><p>Text</p>"#));
        assert!(!html_has_video_metadata(r#"<video src="javascript:alert(1)"></video>"#));
    }

    #[test]
    fn generic_audio_or_picture_source_does_not_establish_video() {
        let prefix = r#"<meta property="og:title" content="Example episode"><meta property="og:image" content="https://example.org/cover.jpg">"#;
        for body in [
            r#"<audio><source src="https://example.org/episode.mp3"></audio>"#,
            r#"<audio><source type="audio/mpeg" src="https://example.org/stream"></audio>"#,
            r#"<picture><source type="image/webp" src="https://example.org/cover.webp"></picture>"#,
            r#"<source src="https://example.org/unknown">"#,
            r#"<video src="https://example.org/episode.m4a"></video>"#,
        ] {
            let html = format!("{prefix}{body}");
            assert!(!html_has_video_metadata(&html), "{body}");
            let url = "https://example.org/episodes/one";
            let entries = extract_html_video_metadata_for_page(&html, Some(url))
                .into_iter().map(|metadata| (url.to_owned(), metadata)).collect::<Vec<_>>();
            assert!(!primary_video_page(&html, url, &entries), "{body}");
        }
        assert!(html_has_video_metadata(r#"<video><source type="video/mp4" src="https://example.org/stream"></video>"#));
        assert!(html_has_video_metadata(r#"<video><source src="https://example.org/clip.webm?token=example"></video>"#));
        assert!(html_has_video_metadata(r#"<video src="https://example.org/stream"></video>"#));
        assert!(html_has_video_metadata(r#"<video><source src="https://example.org/stream"></video>"#));
        assert!(html_has_video_metadata(r#"<VIDEO><SOURCE src="https://example.org/manifest" type="application/vnd.apple.mpegurl"></VIDEO>"#));
        assert!(!html_has_video_metadata(r#"<video></video><audio><source src="https://example.org/stream"></audio>"#));
        assert!(!html_has_video_metadata(r#"<audio><source src="https://example.org/clip.webm"></audio>"#));
        assert!(!html_has_video_metadata(r#"<!-- <video src="https://example.org/stream"></video> -->"#));
        assert!(!html_has_video_metadata(r#"<script>const markup = '<video src="https://example.org/stream">';</script>"#));
    }

    #[test]
    fn html_extraction_removes_non_content_and_decodes_entities() {
        let html = concat!(
            "<html><head><title>Tea &amp; Coffee &#x2605;</title>",
            "<style>hidden_style_token</style>",
            "<script>hidden_script_token</script></head>",
            "<body>Hello&nbsp;world <b>bold</b><!-- hidden_comment_token -->",
            "<noscript>hidden_noscript_token</noscript></body></html>"
        );
        let text = html_to_text(html);
        assert!(text.contains("Hello world"));
        assert!(text.contains("bold"));
        assert!(!text.contains("hidden_style_token"));
        assert!(!text.contains("hidden_script_token"));
        assert!(!text.contains("hidden_comment_token"));
        assert!(!text.contains("hidden_noscript_token"));
        assert_eq!(extract_html_title(html).as_deref(), Some("Tea & Coffee ★"));
    }

    #[test]
    fn html_extraction_handles_greater_than_inside_quoted_attributes() {
        let html = r#"<div data-note="a > b">visible searchable text</div>"#;
        assert_eq!(html_to_text(html), "visible searchable text");
    }

    #[test]
    fn raw_text_closing_tag_requires_a_name_boundary() {
        let html = "<script>var x = '</scripture>'; hidden_script_token</script><p>visible token</p>";
        let text = html_to_text(html);
        assert!(!text.contains("hidden_script_token"));
        assert!(text.contains("visible token"));
    }

    #[test]
    fn html_title_opening_tag_handles_greater_than_inside_attributes() {
        assert_eq!(
            extract_html_title(r#"<title data-note="a > b">Correct title</title>"#).as_deref(),
            Some("Correct title")
        );
    }

    #[test]
    fn html_title_handles_attributes_and_malformed_missing_title() {
        assert_eq!(
            extract_html_title("<TITLE lang='en'>A &lt; B</TITLE>").as_deref(),
            Some("A < B")
        );
        assert_eq!(extract_html_title("<html><body>no title</body></html>"), None);
    }

    #[test]
    fn html_link_extraction_resolves_safe_links_and_honors_nofollow() {
        let html = r#"
            <a href="/AboutUs">About</a>
            <a rel="nofollow" href="/skip">Skip</a>
            <a href="http://127.0.0.1/private">Private</a>
            <a href="https://example.org/AboutUs#section">Duplicate</a>
            <a href="mailto:hello@example.org">Mail</a>
        "#;
        let links = extract_html_links(html, "https://example.org/start");
        assert_eq!(links, vec!["https://example.org/AboutUs"]);
        assert_eq!(extract_html_links(
            r#"<script>const fake = '<a href="/fake">';</script><!-- <a href="/comment"> --><a href="/real">x</a>"#,
            "https://example.org/"
        ), vec!["https://example.org/real"]);
        assert!(extract_html_links(
            r#"<meta name="robots" content="nofollow"><a href="/blocked">x</a>"#,
            "https://example.org/"
        ).is_empty());
        assert!(header_has_nofollow(&[("X-Robots-Tag".into(), "nofollow".into())]));
        assert!(extract_html_links(
            r#"<meta name="MobsterBot/0.1" content="nofollow"><a href="/blocked">x</a>"#,
            "https://example.org/"
        ).is_empty());
    }

    #[test]
    fn noindex_directives_in_headers_and_meta_tags_are_respected() {
        assert!(header_has_noindex(&[("X-Robots-Tag".into(), "noindex, nofollow".into())]));
        assert!(header_has_noindex(&[("x-robots-tag".into(), "MobsterBot: noindex".into())]));
        assert!(!header_has_noindex(&[("X-Robots-Tag".into(), "index, follow".into())]));
        assert!(html_has_noindex(r#"<meta name="robots" content="index, noindex">"#));
        assert!(html_has_noindex(r#"<META content='none' name='MobsterBot'>"#));
        assert!(html_has_noindex(r#"<meta name="MobsterBot/0.1" content="noindex">"#));
        assert!(!html_has_noindex(r#"<meta name="googlebot" content="noindex">"#));
        assert!(!html_has_noindex(r#"<meta name="robots" content="index, follow">"#));
    }

    #[test]
    fn response_charset_decoding_supports_windows_1252_and_rejects_unknown() {
        let decoded = decode_response_text("text/plain; charset=windows-1252", &[0x63, 0x61, 0x66, 0xe9]).unwrap();
        assert_eq!(decoded, "café");
        assert!(decode_response_text("text/plain; charset=not-a-real-charset", b"text").is_none());
        assert!(decode_response_text("text/plain; charset=utf-8", &[0xff]).is_none());
    }

    #[test]
    fn html_extraction_output_respects_body_byte_limit() {
        let html = format!("<p>{}</p>", "é".repeat(MAX_BODY_BYTES));
        let text = html_to_text(&html);
        assert!(text.len() <= MAX_BODY_BYTES);
        assert!(text.is_char_boundary(text.len()));
    }

    #[test]
    fn fixture_ingests_and_is_searchable() {
        let temp = tempfile::tempdir().unwrap();
        let (index, fields) = open_or_create_index(temp.path()).unwrap();
        let fixture = Path::new(env!("CARGO_MANIFEST_DIR")).join("fixtures/seed.jsonl");
        let ingested = ingest_jsonl(&index, &fields, &fixture).unwrap();
        assert_eq!(ingested, 4);

        let reader = index.reader().unwrap();
        let searcher = reader.searcher();
        let parser = QueryParser::for_index(&index, vec![fields.title, fields.body]);
        let query = parser.parse_query("robots").unwrap();
        let hits = searcher.search(&query, &TopDocs::with_limit(10).order_by_score()).unwrap();
        assert!(!hits.is_empty());
    }

    #[test]
    fn query_validation_rejects_empty_and_oversized_queries() {
        assert!(validate_query("   ").is_err());
        assert!(validate_query(&"a".repeat(MAX_QUERY_CHARS + 1)).is_err());
        assert_eq!(validate_query("mobster search").unwrap(), "mobster search");
    }

    #[test]
    fn snippets_are_bounded() {
        let body = "word ".repeat(100);
        let snippet = make_snippet(&body, "word");
        assert!(snippet.chars().count() <= 222);
    }

    #[test]
    fn snippets_anchor_on_any_matching_query_term() {
        let body = format!("{} matching bar term {}", "unrelated ".repeat(40), "context ".repeat(20));
        let snippet = make_snippet(&body, "missing OR bar");
        assert!(snippet.contains("bar"));
        assert!(!snippet.starts_with("unrelated unrelated"));
    }

    #[test]
    fn unicode_case_expansion_does_not_break_snippet_offsets() {
        // The lowercase form of İ contains more bytes than the original
        // character. Matching must still slice only at original UTF-8 boundaries.
        let body = format!("{} target {}", "İ".repeat(120), "context ".repeat(20));
        let snippet = make_snippet(&body, "target");
        assert!(snippet.contains("target"));
        assert!(snippet.chars().count() <= 222);
    }

    #[test]
    fn bounded_jsonl_reader_discards_oversized_line_and_recovers() {
        let oversized = "x".repeat(32);
        let input = format!("{oversized}\n{{\"ok\":true}}\n");
        let mut reader = std::io::Cursor::new(input.into_bytes());
        let mut buffer = Vec::new();

        assert_eq!(read_bounded_line(&mut reader, &mut buffer, 16).unwrap(), Some(false));
        assert_eq!(read_bounded_line(&mut reader, &mut buffer, 16).unwrap(), Some(true));
        assert_eq!(serde_json::from_slice::<serde_json::Value>(&buffer).unwrap()["ok"], true);
        assert_eq!(read_bounded_line(&mut reader, &mut buffer, 16).unwrap(), None);
    }

    #[test]
    fn bounded_jsonl_reader_accepts_exact_limit_and_final_line_without_newline() {
        let input = b"12345678\nabcdefgh";
        let mut reader = std::io::Cursor::new(input.as_slice());
        let mut buffer = Vec::new();

        assert_eq!(read_bounded_line(&mut reader, &mut buffer, 9).unwrap(), Some(true));
        assert_eq!(buffer, b"12345678\n");
        assert_eq!(read_bounded_line(&mut reader, &mut buffer, 8).unwrap(), Some(true));
        assert_eq!(buffer, b"abcdefgh");
        assert_eq!(read_bounded_line(&mut reader, &mut buffer, 8).unwrap(), None);
    }

    #[test]
    fn ingestion_limits_are_explicit_and_bounded() {
        assert!(MAX_URL_BYTES < 4_096);
        assert!(MAX_TITLE_BYTES < 1_024);
        assert!(MAX_DESCRIPTION_BYTES < 8_192);
        assert!(MAX_BODY_BYTES <= 1_048_576);
    }

    #[test]
    fn jsonl_body_match_appears_in_snippet_when_description_is_present() {
        let temp = tempfile::tempdir().unwrap();
        let input = temp.path().join("description-and-body.jsonl");
        let (index, fields) = open_or_create_index(temp.path()).unwrap();

        std::fs::write(
            &input,
            r#"{"url":"https://example.org/body-match","title":"A short page","description":"A general introduction that does not contain the search term","body":"The body contains a distinctive quartzneedle phrase for retrieval."}"#,
        ).unwrap();

        assert_eq!(ingest_jsonl(&index, &fields, &input).unwrap(), 1);
        let reader = index.reader().unwrap();
        let searcher = reader.searcher();
        let parser = QueryParser::for_index(&index, vec![fields.title, fields.body]);
        let query = parser.parse_query("quartzneedle").unwrap();
        let hits = searcher.search(&query, &TopDocs::with_limit(10).order_by_score()).unwrap();
        assert_eq!(hits.len(), 1);

        let doc: TantivyDocument = searcher.doc(hits[0].1).unwrap();
        let stored_snippet = doc.get_first(fields.snippet).and_then(|value| value.as_str()).unwrap();
        assert!(make_snippet(stored_snippet, "quartzneedle").contains("quartzneedle"));
    }

    #[test]
    fn jsonl_description_is_searchable_even_when_body_is_empty() {
        let temp = tempfile::tempdir().unwrap();
        let input = temp.path().join("description-only.jsonl");
        let (index, fields) = open_or_create_index(temp.path()).unwrap();

        std::fs::write(
            &input,
            r#"{"url":"https://example.org/description","title":"A short page","description":"distinctive description phrase","body":""}"#,
        ).unwrap();

        assert_eq!(ingest_jsonl(&index, &fields, &input).unwrap(), 1);
        let reader = index.reader().unwrap();
        let searcher = reader.searcher();
        let parser = QueryParser::for_index(&index, vec![fields.title, fields.body]);
        let query = parser.parse_query("distinctive").unwrap();
        assert_eq!(searcher.search(&query, &TopDocs::with_limit(10).order_by_score()).unwrap().len(), 1);
    }

    #[test]
    fn video_fingerprint_keeps_distinct_clips_with_shared_text_separate() {
        let first = VideoMetadata {
            title: Some("Same page title".into()),
            description: Some("Same description".into()),
            thumbnail_url: Some("https://cdn.example.org/first.jpg".into()),
            duration: Some("PT1M".into()),
            published_at: Some("2026-12-01".into()),
        };
        let second = VideoMetadata {
            thumbnail_url: Some("https://cdn.example.org/second.jpg".into()),
            duration: Some("PT2M".into()),
            ..first.clone()
        };
        let first_hash = video_content_fingerprint(
            "https://example.org/channel",
            "Same page title",
            "Same description shared page text",
            &first,
        );
        let second_hash = video_content_fingerprint(
            "https://example.org/channel",
            "Same page title",
            "Same description shared page text",
            &second,
        );
        assert_ne!(first_hash, second_hash);
        assert_eq!(
            first_hash,
            video_content_fingerprint(
                "https://example.org/channel",
                "Same page title",
                "Same description shared page text",
                &first,
            )
        );
        assert_ne!(
            first_hash,
            video_content_fingerprint(
                "https://mirror.example.org/channel",
                "Same page title",
                "Same description shared page text",
                &first,
            )
        );
    }

    #[test]
    fn content_fingerprint_is_stable_and_separates_content_types() {
        assert_eq!(
            content_fingerprint("Title", "same body", "web"),
            content_fingerprint("Title", "same body", "web")
        );
        assert_ne!(
            content_fingerprint("Title", "same body", "web"),
            content_fingerprint("Title", "same body", "video")
        );
        assert_ne!(
            content_fingerprint("Title", "same body", "web"),
            content_fingerprint("Title", "different body", "web")
        );
    }

    #[test]
    fn identical_content_at_different_urls_is_indexed_once() {
        let temp = tempfile::tempdir().unwrap();
        let input = temp.path().join("cross-url-duplicates.jsonl");
        let (index, fields) = open_or_create_index(temp.path()).unwrap();
        std::fs::write(
            &input,
            concat!(
                r#"{"url":"https://example.org/first","title":"Same title","body":"identical searchable payload"}"#,
                "\n",
                r#"{"url":"https://mirror.example/second","title":"Same title","body":"identical searchable payload"}"#
            ),
        ).unwrap();

        assert_eq!(ingest_jsonl(&index, &fields, &input).unwrap(), 2);
        let reader = index.reader().unwrap();
        let searcher = reader.searcher();
        let parser = QueryParser::for_index(&index, vec![fields.title, fields.body]);
        let query = parser.parse_query("identical").unwrap();
        let hits = searcher.search(&query, &TopDocs::with_limit(10).order_by_score()).unwrap();
        assert_eq!(hits.len(), 1);
        let doc: TantivyDocument = searcher.doc(hits[0].1).unwrap();
        assert_eq!(doc.get_first(fields.url).and_then(|value| value.as_str()), Some("https://mirror.example/second"));
    }

    #[test]
    fn duplicate_urls_in_one_batch_keep_the_last_record() {
        let temp = tempfile::tempdir().unwrap();
        let input = temp.path().join("duplicates.jsonl");
        let (index, fields) = open_or_create_index(temp.path()).unwrap();

        std::fs::write(
            &input,
            concat!(
                r#"{"url":"https://example.org/item","title":"Old title","body":"first token"}"#,
                "\n",
                r#"{"url":"https://example.org/item","title":"Updated title","body":"second token"}"#
            ),
        ).unwrap();

        assert_eq!(ingest_jsonl(&index, &fields, &input).unwrap(), 2);
        let reader = index.reader().unwrap();
        let searcher = reader.searcher();
        let parser = QueryParser::for_index(&index, vec![fields.title, fields.body]);
        let first = parser.parse_query("first").unwrap();
        let second = parser.parse_query("second").unwrap();
        assert!(searcher.search(&first, &TopDocs::with_limit(10).order_by_score()).unwrap().is_empty());
        assert_eq!(searcher.search(&second, &TopDocs::with_limit(10).order_by_score()).unwrap().len(), 1);
    }

    #[test]
    fn reingesting_a_url_replaces_its_previous_document() {
        let temp = tempfile::tempdir().unwrap();
        let input = temp.path().join("one.jsonl");
        let (index, fields) = open_or_create_index(temp.path()).unwrap();

        std::fs::write(
            &input,
            r#"{"url":"https://example.org/item","title":"Old searchable title","body":"obsolete token"}"#,
        ).unwrap();
        assert_eq!(ingest_jsonl(&index, &fields, &input).unwrap(), 1);

        std::fs::write(
            &input,
            r#"{"url":"https://example.org/item","title":"New searchable title","body":"current token"}"#,
        ).unwrap();
        assert_eq!(ingest_jsonl(&index, &fields, &input).unwrap(), 1);

        let reader = index.reader().unwrap();
        let searcher = reader.searcher();
        let parser = QueryParser::for_index(&index, vec![fields.title, fields.body]);
        let old_query = parser.parse_query("obsolete").unwrap();
        let new_query = parser.parse_query("current").unwrap();
        let old_hits = searcher.search(&old_query, &TopDocs::with_limit(10).order_by_score()).unwrap();
        let new_hits = searcher.search(&new_query, &TopDocs::with_limit(10).order_by_score()).unwrap();
        assert!(old_hits.is_empty());
        assert_eq!(new_hits.len(), 1);
    }
}