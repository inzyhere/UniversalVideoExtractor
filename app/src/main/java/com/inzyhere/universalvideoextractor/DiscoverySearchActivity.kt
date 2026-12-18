package com.inzyhere.universalvideoextractor

import android.content.Context
import android.content.ComponentName
import android.content.ServiceConnection
import android.os.IBinder
import android.content.Intent
import android.os.Bundle
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.rememberScrollState
import androidx.compose.ui.input.nestedscroll.nestedScroll
import androidx.compose.ui.input.nestedscroll.NestedScrollConnection
import androidx.compose.ui.input.nestedscroll.NestedScrollSource
import androidx.compose.ui.geometry.Offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.GridItemSpan
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.items as gridItems
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.ArrowBack
import androidx.compose.material.icons.outlined.Clear
import androidx.compose.material.icons.outlined.Tune
import androidx.compose.material.icons.outlined.Download
import androidx.compose.material.icons.outlined.History
import androidx.compose.material.icons.outlined.MusicNote
import androidx.compose.material.icons.outlined.PlayArrow
import androidx.compose.material.icons.outlined.Pause
import androidx.compose.material.icons.outlined.Search
import androidx.compose.material.icons.outlined.SmartDisplay
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.slideInVertically
import androidx.compose.animation.slideOutVertically
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.TextField
import androidx.compose.material3.TextFieldDefaults
import androidx.compose.material3.Surface
import androidx.compose.material3.Button
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.TextButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.luminance
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.platform.LocalSoftwareKeyboardController
import coil.compose.AsyncImage
import com.google.firebase.auth.FirebaseAuth
import com.chaquo.python.Python
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.collect
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONObject
import org.json.JSONArray
import java.net.HttpURLConnection
import java.net.URL
import android.net.Uri

private data class DiscoverySearchResult(
    val id: String,
    val title: String,
    val url: String,
    val thumbnail: String,
    val uploader: String,
    val duration: Int,
    val platform: String,
    val viewCount: Long = 0L,
    val likeCount: Long = 0L,
    val creatorFollowers: Long = 0L,
    val channelId: String = "",
    val channelUrl: String = "",
    val creatorAvatar: String = "",
    val isLive: Boolean = false,
    val liveStatus: String = "",
    val width: Int = 0,
    val height: Int = 0,
    val artist: String = "",
    val album: String = "",
    val genre: String = "",
    val sourcePageOnly: Boolean = false
)



private data class MobsterIndexedVideo(
    val id: String, val title: String, val url: String, val domain: String, val thumbnail: String,
    val creator: String, val duration: Int, val relevance: Int
)
private data class MobsterVideoPage(val results: List<MobsterIndexedVideo>, val hasMore: Boolean, val partial: Boolean, val nextCursor: String?, val personalized: Boolean = false, val discovery: String = "idle")

/** Device-local account-scoped engagement. Explicit query relevance always wins. */
private fun personalizeIndexedVideos(rows: List<MobsterIndexedVideo>, query: String, profile: JSONObject): List<MobsterIndexedVideo> {
    fun recent(key: String, limit: Int = 30): List<String> {
        val a = profile.optJSONArray(key) ?: return emptyList()
        return (maxOf(0, a.length()-limit) until a.length()).mapNotNull { index ->
            a.optString(index).takeIf { it.isNotBlank() }?.take(2048)
        }
    }
    val affinity = profile.optJSONObject("creator_affinity")
    val creators = mutableMapOf<String, Double>()
    affinity?.let { values ->
        val keys = values.keys()
        while (keys.hasNext() && creators.size < 500) {
            val key = keys.next()
            creators[key] = values.optDouble(key, 0.0)
        }
    }
    val blocked = profile.optJSONArray("blocked_urls")
    val blockedUrls = if (blocked == null) emptySet() else
        (0 until blocked.length()).map { blocked.optString(it) }.toSet()
    val signals = IndexedVideoRanking.Signals(
        history = listOf("watched_titles", "liked_titles", "saved_titles", "searched_queries",
            "disliked_titles", "skipped_titles").associateWith { recent(it) },
        creators = creators,
        followed = recent("followed_creators", 500).toSet(),
        blocked = blockedUrls,
        strength = profile.optDouble("personalization_strength", 0.65)
    )
    return IndexedVideoRanking.rank(rows, query, signals,
        { it.relevance }, { it.title }, { it.creator }, { it.url })
}

private suspend fun searchMobsterVideoIndex(query: String, page: Int, suggestionsOnly: Boolean = false, cursor: String? = null, owner: String? = null): MobsterVideoPage =
    withContext(Dispatchers.IO) {
        val baseUrl = BuildConfig.MOBSTER_SEARCH_API_BASE_URL.trim().trimEnd('/')
        require(baseUrl.startsWith("https://"))
        val continuation = cursor?.let {
            require(it.length in 1..2048 && it.matches(Regex("[A-Za-z0-9_-]+")))
            "&cursor=" + Uri.encode(it)
        }.orEmpty()
        require(page == 0 || cursor != null)
        val path = "/search?q=${Uri.encode(query)}&page=$page&limit=20&kind=${if (suggestionsOnly) "suggest" else "video"}$continuation"
        require(owner == null || !suggestionsOnly)
        val payload = if (owner != null) MobsterSearchAccountApi.search(owner,path + "&personalized=1") else {
        val connection = (URL("$baseUrl/v1$path").openConnection() as HttpURLConnection).apply {
            requestMethod = "GET"
            instanceFollowRedirects = false
            connectTimeout = 8_000
            readTimeout = 12_000
            setRequestProperty("Accept","application/json")
        }
        try {
            check(connection.responseCode in 200..299) { "Video search unavailable" }
            val maxBytes = 2 * 1024 * 1024
            require(connection.contentLengthLong <= maxBytes)
            val body = connection.inputStream.use { stream ->
                val output = java.io.ByteArrayOutputStream()
                val buffer = ByteArray(8192)
                while (true) {
                    val n = stream.read(buffer)
                    if (n < 0) break
                    require(output.size() + n <= maxBytes)
                    output.write(buffer,0,n)
                }
                output.toString(Charsets.UTF_8.name())
            }
            JSONObject(body)
        } finally { connection.disconnect() }
        }
            require(payload.optString("query") == query && payload.optInt("page",-1) == page &&
                payload.opt("has_more") is Boolean)
            val array = payload.getJSONArray("results")
            require(array.length() <= 20)
            fun safe(value: String): String {
                if (value.length !in 1..2048 || value.any { it.isWhitespace() || it.code < 32 || it.code == 92 }) return ""
                val uri = runCatching { Uri.parse(value) }.getOrNull() ?: return ""
                return value.takeIf { uri.scheme.equals("https",true) &&
                    !uri.host.isNullOrBlank() && uri.userInfo.isNullOrBlank() && uri.port in setOf(-1,443) }.orEmpty()
            }
            val parsed = buildList {
                for (index in 0 until array.length()) {
                    val item = array.optJSONObject(index) ?: continue
                    if (item.optString("content_type") != "video" || item.optString("playback_policy") != "source_page_only") continue
                    val raw = safe(item.optString("url"))
                    val title = item.optString("title").trim().take(300)
                    if (raw.isBlank() || title.isBlank()) continue
                    val id = item.optString("video_id")
                    if (!id.matches(Regex("[0-9a-f]{64}"))) continue
                    add(MobsterIndexedVideo(id,title,raw,Uri.parse(raw).host.orEmpty(),
                        safe(item.optString("thumbnail_url")),item.optString("creator").take(160),
                        item.optString("duration").toIntOrNull()?.coerceIn(0,864000) ?: 0,
                        item.optInt("relevance_tier",0).coerceIn(0,200)))
                }
            }.distinctBy { it.id }
            val more = payload.optBoolean("has_more")
            val next = payload.optString("next_cursor").takeIf {
                !payload.isNull("next_cursor") && it.length in 1..2048 && it.matches(Regex("[A-Za-z0-9_-]+"))
            }
            require(more == (next != null))
            MobsterVideoPage(parsed,more,payload.optBoolean("partial"),next,payload.optBoolean("personalized"),payload.optString("discovery","idle"))
    }

private fun webSearchConfigured(): Boolean = BuildConfig.MOBSTER_SEARCH_API_BASE_URL.startsWith("https://")

private fun isShortSearchResult(item: DiscoverySearchResult): Boolean {
    val url = item.url.lowercase()
    return MobsterMediaSurfacePolicy.shortCandidate(url, item.duration, item.width, item.height)
}

private data class DiscoveryPlaylistResult(
    val id: String,
    val title: String,
    val url: String,
    val thumbnail: String,
    val uploader: String,
    val videoCount: Int,
    val platform: String
)

class DiscoverySearchActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        // This is a full-screen destination, not a transparent overlay on MainActivity.
        // Give the window an opaque theme background so the Home bottom bar cannot
        // bleed through the gesture/navigation area behind the search screen.
        val windowBackground = android.util.TypedValue()
        if (theme.resolveAttribute(android.R.attr.colorBackground, windowBackground, true)) {
            window.setBackgroundDrawable(android.graphics.drawable.ColorDrawable(windowBackground.data))
            window.navigationBarColor = windowBackground.data
        }
        val initialQuery = intent.getStringExtra(EXTRA_QUERY).orEmpty()
        val initialTab = intent.getStringExtra(EXTRA_INITIAL_TAB).orEmpty()
        setContent {
            MobsterAppTheme {
                DiscoverySearchScreen(
                    initialQuery = initialQuery,
                    initialTab = initialTab,
                    onBack = { finish() },
                    onNavigate = { destination ->
                        if (destination != 6) {
                            startActivity(Intent(this@DiscoverySearchActivity, MainActivity::class.java).apply {
                                addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP)
                                putExtra(MainActivity.EXTRA_OPEN_TAB, destination)
                            })
                            finish()
                        }
                    },
                    onReturnResults = { term, payload ->
                        setResult(RESULT_OK, Intent().putExtra(EXTRA_RESULTS_JSON, payload)
                            .putExtra(EXTRA_RESULT_QUERY, term))
                        finish()
                    }
                )
            }
        }
    }

    companion object {
        const val EXTRA_QUERY = "com.inzyhere.mobster.DISCOVERY_QUERY"
        const val EXTRA_INITIAL_TAB = "com.inzyhere.mobster.DISCOVERY_INITIAL_TAB"
        const val EXTRA_RESULTS_JSON = "com.inzyhere.mobster.DISCOVERY_RESULTS_JSON"
        const val EXTRA_RESULT_QUERY = "com.inzyhere.mobster.DISCOVERY_RESULT_QUERY"
    }
}

@Composable
private fun DiscoverySearchScreen(
    initialQuery: String,
    initialTab: String,
    onBack: () -> Unit,
    onNavigate: (Int) -> Unit,
    onReturnResults: (String, String) -> Unit
) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val focusManager = LocalFocusManager.current
    val searchFocus = remember { FocusRequester() }
    val keyboard = LocalSoftwareKeyboardController.current
    val defaultQuery = initialQuery.trim()
    var query by remember { mutableStateOf(defaultQuery) }
    var selectedTab by remember {
        mutableStateOf(
            initialTab.takeIf { it in setOf("All", "Web", "Videos", "Playlists", "Music", "Shorts", "Live", "Movies", "Series") } ?: "All"
        )
    }
    var results by remember { mutableStateOf(emptyList<DiscoverySearchResult>()) }
    val videoSearchOwner by MobsterSession.accountId.collectAsState()
    var directoryJob by remember { mutableStateOf<kotlinx.coroutines.Job?>(null) }
    var directoryBusy by remember(videoSearchOwner) { mutableStateOf(false) }
    var directoryBlocks by remember(videoSearchOwner) { mutableStateOf(emptySet<String>()) }
    var previousOwner by remember { mutableStateOf(videoSearchOwner) }
    var directoryResults by remember(videoSearchOwner) { mutableStateOf(emptyList<MobsterIndexedVideo>()) }
    var directoryPage by remember(videoSearchOwner) { mutableStateOf(0) }
    var directoryCursor by remember(videoSearchOwner) { mutableStateOf<String?>(null) }
    var directoryHasMore by remember(videoSearchOwner) { mutableStateOf(false) }
    var directoryError by remember(videoSearchOwner) { mutableStateOf("") }
    var directoryEmptyPages by remember(videoSearchOwner) { mutableStateOf(0) }
    var directoryPersonalizedOwner by remember(videoSearchOwner) { mutableStateOf<String?>(null) }
    var syncedHistory by remember(videoSearchOwner) { mutableStateOf<MobsterSearchAccountApi.History?>(null) }
    var historyBusy by remember(videoSearchOwner) { mutableStateOf(false) }
    var historyError by remember(videoSearchOwner) { mutableStateOf("") }
    LaunchedEffect(videoSearchOwner) {
        val owner = videoSearchOwner ?: return@LaunchedEffect
        if (!MobsterSearchAccountApi.available(owner)) return@LaunchedEffect
        historyBusy = true
        try {
            val state = MobsterSearchAccountApi.history(owner)
            if (MobsterSession.accountId.value == owner) syncedHistory = state
        } catch (cancelled: kotlinx.coroutines.CancellationException) { throw cancelled }
        catch (_: Exception) {
            if (MobsterSession.accountId.value == owner) historyError = "Search history sync unavailable."
        } finally {
            if (MobsterSession.accountId.value == owner) historyBusy = false
        }
    }
    var globalResults by remember { mutableStateOf(emptyList<DiscoverySearchResult>()) }
    var musicContinuation by remember { mutableStateOf("{}") }
    var playlists by remember { mutableStateOf(emptyList<DiscoveryPlaylistResult>()) }
    var suggestions by remember { mutableStateOf(emptyList<String>()) }
    // Bounded, screen-local cache of actual returned titles, isolated by tab.
    var suggestionTitles by remember(videoSearchOwner) { mutableStateOf(emptyMap<String, List<String>>()) }
    val auth = remember { FirebaseAuth.getInstance() }
    var signedInUid by remember { mutableStateOf(auth.currentUser?.takeUnless { it.isAnonymous }?.uid) }
    DisposableEffect(auth) {
        val listener = FirebaseAuth.AuthStateListener {
            signedInUid = it.currentUser?.takeUnless { user -> user.isAnonymous }?.uid
        }
        auth.addAuthStateListener(listener)
        onDispose { auth.removeAuthStateListener(listener) }
    }
    val engagementEventsRevision by MobsterCloudInteractions.engagementEventsRevisionFlow.collectAsState()
    var history by remember(videoSearchOwner) { mutableStateOf(FeedEngagement.searchHistory(context)) }
    LaunchedEffect(videoSearchOwner, signedInUid, engagementEventsRevision) {
        MobsterCloudInteractions.awaitEngagementEvents()
        history = FeedEngagement.searchHistory(context)
    }
    var loading by remember { mutableStateOf(false) }
    var hasMore by remember { mutableStateOf(false) }
    var globalCursor by remember { mutableStateOf<String?>(null) }
    var page by remember { mutableStateOf(0) }
    var consecutiveEmptyPages by remember { mutableStateOf(0) }
    var searchGeneration by remember { mutableStateOf(0) }
    LaunchedEffect(videoSearchOwner) {
        searchGeneration += 1
        loading = false
    }
    var status by remember { mutableStateOf("") }
    var hasSearched by remember { mutableStateOf(false) }
    var selectedProvider by remember { mutableStateOf("All providers") }
    var showProviderFilters by remember { mutableStateOf(false) }
    var searchChromeVisible by remember { mutableStateOf(true) }
    var activePreviewUrl by remember(videoSearchOwner) { mutableStateOf<String?>(null) }
    DisposableEffect(activePreviewUrl) {
        val owned = activePreviewUrl
        if (owned != null) MobsterInlineVideoSurface.owner.value = owned
        onDispose {
            if (owned != null && MobsterInlineVideoSurface.owner.value == owned)
                MobsterInlineVideoSurface.owner.value = null
        }
    }
    LaunchedEffect(VideoPresentation.active) {
        if (VideoPresentation.active) activePreviewUrl = null
    }
    fun clearVideoPreview() {
        activePreviewUrl = null
        VideoPresentation.close()
        MobsterPlaybackService.stopForSurfaceChange()
    }
    val nativeMusicOwner by MobsterSession.accountId.collectAsState()
    val nativeMusicEnabled = hasSearched && selectedTab == "Music" &&
        query.trim().length in 2..100 && BuildConfig.MOBSTER_ACCOUNT_API_URL.isNotBlank()
    var nativeMusicTracks by remember(nativeMusicOwner, searchGeneration, selectedTab, query) {
        mutableStateOf(emptyList<PlayerQueueItem>())
    }
    var nativeMusicCursor by remember(nativeMusicOwner, searchGeneration, selectedTab, query) {
        mutableStateOf<String?>(null)
    }
    var nativeMusicBusy by remember(nativeMusicOwner, searchGeneration, selectedTab, query) {
        mutableStateOf(nativeMusicEnabled)
    }
    var nativeMusicFailed by remember(nativeMusicOwner, searchGeneration, selectedTab, query) {
        mutableStateOf(false)
    }
    var nativeMusicRequest by remember(nativeMusicOwner, searchGeneration, selectedTab, query) {
        mutableStateOf(0)
    }
    var nativeMusicEmptyPages by remember(nativeMusicOwner, searchGeneration, selectedTab, query) {
        mutableStateOf(0)
    }
    LaunchedEffect(nativeMusicOwner, searchGeneration, selectedTab, query, nativeMusicEnabled, nativeMusicRequest) {
        if (!nativeMusicEnabled) return@LaunchedEffect
        val owner = nativeMusicOwner
        val generation = searchGeneration
        val term = query.trim()
        val cursor = nativeMusicCursor
        nativeMusicBusy = true
        nativeMusicFailed = false
        try {
            val response = MobsterMusicFeedApi.page(owner, cursor, "search:" + term)
            if (MobsterSession.accountId.value == owner && searchGeneration == generation &&
                selectedTab == "Music" && hasSearched && query.trim() == term) {
                val previousSize = nativeMusicTracks.size
                nativeMusicTracks = (nativeMusicTracks + response.tracks).distinctBy { it.url }.take(300)
                nativeMusicCursor = response.cursor?.takeUnless { it == cursor || nativeMusicTracks.size >= 300 }
                nativeMusicEmptyPages = if (nativeMusicTracks.size == previousSize) nativeMusicEmptyPages + 1 else 0
                if (nativeMusicCursor != null && nativeMusicEmptyPages >= 3) nativeMusicFailed = true
            }
        } catch (cancelled: kotlinx.coroutines.CancellationException) {
            throw cancelled
        } catch (_: Exception) {
            nativeMusicFailed = true
        } finally {
            nativeMusicBusy = false
        }
    }
    val searchChromeScrollConnection = remember {
        object : NestedScrollConnection {
            override fun onPreScroll(available: Offset, source: NestedScrollSource): Offset {
                if (available.y < -6f) searchChromeVisible = false
                else if (available.y > 6f) searchChromeVisible = true
                return Offset.Zero
            }
        }
    }

    fun surfaceFor(tab: String): String = when (tab) {
        "Videos" -> "videos"
        "Music" -> "music"
        "Shorts" -> "shorts"
        "Live" -> "live"
        else -> "search"
    }

    fun searchVideoItem(item: DiscoverySearchResult) = PlayerQueueItem(
        url = item.url, title = item.title, thumbnail = item.thumbnail, uploader = item.uploader,
        platform = item.platform, channelId = item.channelId, channelUrl = item.channelUrl)

    fun indexedSearchItem(video: MobsterIndexedVideo) = DiscoverySearchResult(video.url, video.title,
        video.url, video.thumbnail, video.creator.ifBlank { video.domain }, video.duration, video.domain,
        sourcePageOnly = true)

    fun searchRows(): List<DiscoverySearchResult> {
        if (selectedTab == "Web") return directoryResults.map(::indexedSearchItem)
        if (!IndexedVideoResults.mixed(selectedTab) || !webSearchConfigured()) return results
        return IndexedVideoResults.merge(directoryResults.map(::indexedSearchItem), results,
            directoryBlocks, DiscoverySearchResult::url) { url ->
                MobsterPlaybackRouter.youtubeVideoId(url)?.let { "youtube:$it" } ?: url
            }
    }

    fun regularVideoQueue(item: DiscoverySearchResult): List<PlayerQueueItem> {
        val source = searchRows()
        val index = source.indexOfFirst { it.url == item.url }
        return if (index < 0 || item.isLive) emptyList() else source.drop(index + 1)
            .filter { !it.isLive && !isShortSearchResult(it) &&
                (selectedProvider == "All providers" || it.platform.equals(selectedProvider, true)) }
            .take(20).map(::searchVideoItem)
    }

    fun previewVideo(item: DiscoverySearchResult) {
        if (item.isLive || selectedTab == "Shorts" || selectedTab == "Music") {
            // Special-purpose surfaces are handled by the existing route below.
            return
        }
        VideoPresentation.close()
        MobsterPlaybackService.selectExplicitVideo(item.url)
        MobsterVideoHandoff.rememberNative(searchVideoItem(item), surfaceFor(selectedTab), regularVideoQueue(item))
        activePreviewUrl = item.url
    }

    fun openMedia(item: DiscoverySearchResult, attach: Boolean = false, fullscreen: Boolean = false) {
        if (selectedTab == "Music" && MobsterPlaybackRouter.youtubeVideoId(item.url) != null) {
            android.widget.Toast.makeText(context, "This source provides video playback only. Choose an audio track.", android.widget.Toast.LENGTH_SHORT).show()
            return
        }
        if (!attach) FeedEngagement.record(context, "watch_start", item.url, item.title, item.uploader, item.platform, query)
        if (!attach) clearVideoPreview()
        else activePreviewUrl = null
        if (selectedTab == "Shorts") {
            val shortResults = results.filter {
                !it.isLive && isShortSearchResult(it) &&
                    (selectedProvider == "All providers" || it.platform.equals(selectedProvider, ignoreCase = true))
            }
            val session = JSONArray().apply {
                shortResults.forEach { result ->
                    put(JSONObject().put("url", result.url).put("title", result.title)
                        .put("thumbnail", result.thumbnail).put("uploader", result.uploader)
                        .put("platform", result.platform).put("duration", result.duration)
                        .put("width", result.width).put("height", result.height)
                        .put("channel_follower_count", result.creatorFollowers)
                        .put("channel_id", result.channelId).put("channel_url", result.channelUrl)
                        .put("creator_avatar", result.creatorAvatar).put("like_count", result.likeCount))
                }
            }
            val startIndex = shortResults.indexOfFirst { it.url == item.url }.coerceAtLeast(0)
            context.startActivity(Intent(context, ShortsSearchPlayerActivity::class.java).apply {
                putExtra(ShortsSearchPlayerActivity.EXTRA_ITEMS, session.toString())
                putExtra(ShortsSearchPlayerActivity.EXTRA_INITIAL_INDEX, startIndex)
            })
            return
        }
        launchMobsterAudioOrActivity(context, (if (selectedTab == "Music") Intent(context, MobsterAudioPlayerActivity::class.java) else Intent(VideoRequest.ACTION)).apply {
            putExtra(VideoRequest.EXTRA_PLAYER_SURFACE, surfaceFor(selectedTab))
            putExtra(VideoRequest.EXTRA_ATTACH_ACTIVE_VIDEO, attach)
            putExtra(VideoRequest.EXTRA_START_FULLSCREEN, fullscreen)
            if (selectedTab == "Music") {
                putExtra(MobsterAudioPlayerActivity.EXTRA_ARTIST, item.artist)
                putExtra(MobsterAudioPlayerActivity.EXTRA_ALBUM, item.album)
            }
            putExtra(VideoRequest.EXTRA_PLAYER_URL, item.url)
            putExtra(VideoRequest.EXTRA_PLAYER_TITLE, item.title)
            putExtra(VideoRequest.EXTRA_PLAYER_THUMBNAIL, item.thumbnail)
            putExtra(VideoRequest.EXTRA_PLAYER_UPLOADER, item.uploader)
            putExtra(VideoRequest.EXTRA_PLAYER_PLATFORM, item.platform)
            putExtra(VideoRequest.EXTRA_PLAYER_CHANNEL_ID, item.channelId)
            putExtra(VideoRequest.EXTRA_PLAYER_CHANNEL_URL, item.channelUrl)
            val currentIndex = results.indexOfFirst { it.url == item.url }
            val queue = if (item.isLive || currentIndex < 0) emptyList() else {
                results.drop(currentIndex + 1)
                    .filter { candidate ->
                        !candidate.isLive &&
                            (if (selectedTab == "Music")
                                MobsterPlaybackRouter.youtubeVideoId(candidate.url) == null
                            else !isShortSearchResult(candidate)) &&
                            (selectedProvider == "All providers" ||
                                candidate.platform.equals(selectedProvider, ignoreCase = true))
                    }
                    .take(20)
                    .map {
                        PlayerQueueItem(
                            url = it.url,
                            title = it.title,
                            thumbnail = it.thumbnail,
                            uploader = it.uploader,
                            platform = it.platform,
                            channelId = it.channelId,
                            channelUrl = it.channelUrl,
                            artist = it.artist,
                            album = it.album,
                            genre = it.genre
                        )
                    }
            }
            putExtra(VideoRequest.EXTRA_PLAYER_QUEUE_JSON, encodePlayerQueue(
                if (selectedTab == "Music") queue else regularVideoQueue(item)))
            // A provider-qualified stable key lets Mobster viewers watching the
            // same live broadcast share one Pulse audience. VOD stays untouched.
            if (item.isLive && item.id.isNotBlank()) {
                val pulseProviderStreamId = mobsterPulseProviderStreamId(item.platform, item.id, item.url)
                val pulseStreamId = pulseProviderStreamId?.let { mobsterPulseStreamId(item.platform, it) }
                if (!pulseStreamId.isNullOrBlank()) {
                    putExtra(VideoRequest.EXTRA_MOBSTER_LIVE_STREAM_ID, pulseStreamId)
                    putExtra(VideoRequest.EXTRA_MOBSTER_LIVE_PROVIDER, item.platform.lowercase())
                    putExtra(VideoRequest.EXTRA_MOBSTER_LIVE_PROVIDER_STREAM_ID, pulseProviderStreamId.orEmpty())
                }
            }
        })
    }

    var downloadTarget by remember { mutableStateOf<DiscoverySearchResult?>(null) }

    fun downloadMedia(item: DiscoverySearchResult) {
        downloadTarget = item
    }

    fun returnResultsToHome() {
        val payload = JSONArray().apply {
            results.forEach { item ->
                put(JSONObject().put("id", item.id).put("title", item.title)
                    .put("url", item.url).put("thumbnail", item.thumbnail)
                    .put("uploader", item.uploader).put("duration", item.duration)
                    .put("platform", item.platform).put("view_count", item.viewCount)
                    .put("like_count", item.likeCount).put("channel_follower_count", item.creatorFollowers)
                    .put("channel_id", item.channelId).put("channel_url", item.channelUrl)
                    .put("creator_avatar", item.creatorAvatar)
                    .put("is_live", item.isLive).put("live_status", item.liveStatus)
                    .put("width", item.width).put("height", item.height))
            }
        }
        onReturnResults(query, payload.toString())
    }


    fun changeSyncedHistory(action: String, term: String? = null) {
        val owner = videoSearchOwner ?: return
        if (!MobsterSearchAccountApi.available(owner) || historyBusy) return
        historyBusy = true
        historyError = ""
        scope.launch {
            try {
                val updated = MobsterSearchAccountApi.history(owner,action,term)
                if (MobsterSession.accountId.value == owner) syncedHistory = updated
            } catch (cancelled: kotlinx.coroutines.CancellationException) { throw cancelled }
            catch (_: Exception) {
                if (MobsterSession.accountId.value == owner) historyError = "Search history sync unavailable."
            } finally {
                if (MobsterSession.accountId.value == owner) historyBusy = false
            }
        }
    }

    fun loadVideoDirectory(clean: String, tab: String, append: Boolean) {
        if (directoryBusy || !webSearchConfigured() || selectedTab != tab || query.trim() != clean) return
        val exclusive = tab == "Web"
        val owner = videoSearchOwner
        val profile = FeedEngagement.profile(context)
        if (!append) {
            val blocks = profile.optJSONArray("blocked_urls")
            directoryBlocks = if (blocks == null) emptySet() else
                (0 until blocks.length()).map { blocks.optString(it) }.toSet()
            directoryPersonalizedOwner = owner?.takeIf {
                MobsterSearchAccountApi.available(it) &&
                    profile.optDouble("personalization_strength",0.65) > 0.0
            }
            if (exclusive && syncedHistory?.enabled == true) changeSyncedHistory("record",clean)
        }
        val requestOwner = directoryPersonalizedOwner
        val requestId = searchGeneration
        val requestedPage = if (append) directoryPage + 1 else 0
        val requestedCursor = if (append) directoryCursor ?: return else null
        directoryBusy = true
        if (exclusive) {
            loading = true
            status = if (append) "Loading…" else "Searching videos…"
        }
        directoryJob = scope.launch {
            try {
                val metered = runCatching {
                    context.getSystemService(android.net.ConnectivityManager::class.java)?.isActiveNetworkMetered
                }.getOrNull() != false
                val intervals = if (metered) longArrayOf(1500, 3500, 6000, 9500)
                    else longArrayOf(700, 1200, 2200, 3600, 5200, 7600)
                var poll = 0
                while (true) {
                    if (requestId != searchGeneration || query.trim() != clean || selectedTab != tab) return@launch
                    if (MobsterSession.accountId.value != owner) return@launch
                    val response = searchMobsterVideoIndex(clean, requestedPage, cursor = requestedCursor, owner = requestOwner)
                    if (MobsterSession.accountId.value != owner) return@launch
                    if (requestId != searchGeneration || query.trim() != clean || selectedTab != tab) return@launch
                    val ordered = if (response.personalized) {
                        // Keep server ordering; retain local explicit URL blocks.
                        response.results.filterNot { it.url in directoryBlocks }
                    } else personalizeIndexedVideos(response.results,clean,profile)
                    require(response.nextCursor == null || response.nextCursor != requestedCursor)
                    val previousCount = directoryResults.size
                    directoryResults = when {
                        append -> (directoryResults + ordered).distinctBy { it.id }
                        poll == 0 -> ordered
                        else -> {
                            // Keep surviving rows stable, drop revoked rows and append new matches.
                            val fresh = ordered.associateBy { it.id }
                            (directoryResults.mapNotNull { fresh[it.id] } + ordered).distinctBy { it.id }
                        }
                    }
                    val pending = !append && response.discovery == "discovering"
                    if (pending && poll < intervals.size) {
                        if (exclusive) status = "Searching videos…"
                        delay(intervals[poll++])
                        continue
                    }
                    directoryEmptyPages = MobsterFeedLookahead.nextEmptySearchPages(
                        directoryEmptyPages, directoryResults.size - (if (append) previousCount else 0))
                    directoryPage = requestedPage
                    directoryCursor = response.nextCursor
                    directoryHasMore = response.hasMore
                    directoryError = when {
                        directoryHasMore && directoryEmptyPages >= MobsterFeedLookahead.MAX_EMPTY_SEARCH_PAGES ->
                            "No new videos in recent batches."
                        pending && directoryResults.isEmpty() -> "Still checking video sources."
                        response.discovery == "limited" && directoryResults.isEmpty() && !directoryHasMore ->
                            "No verified matches in the current index."
                        response.partial && directoryResults.isEmpty() && !directoryHasMore ->
                            "Some video sources are unavailable."
                        else -> ""
                    }
                    if (exclusive) status = when {
                        directoryResults.isNotEmpty() -> "${directoryResults.size} videos"
                        directoryError.isNotBlank() -> directoryError
                        else -> "No videos found"
                    }
                    break
                }
            } catch (cancelled: kotlinx.coroutines.CancellationException) {
                throw cancelled
            } catch (error: Exception) {
                if (MobsterSession.accountId.value == owner && requestId == searchGeneration && query.trim() == clean && selectedTab == tab) {
                    directoryError = if (directoryResults.isNotEmpty()) "Couldn't load more results."
                        else "Video search unavailable."
                    if (exclusive) status = "Video search unavailable"
                }
            } finally {
                if (MobsterSession.accountId.value == owner && requestId == searchGeneration && selectedTab == tab) {
                    directoryBusy = false
                    if (exclusive) loading = false
                }
            }
        }
    }

    fun runSearch(term: String, tab: String = selectedTab, append: Boolean = false, attempt: Int = 0) {
        val clean = term.trim()
        if (clean.isBlank() || (append && loading)) return
        if (!append && attempt == 0) {
            clearVideoPreview()
            directoryJob?.cancel()
            directoryBusy = false
            directoryResults = emptyList()
            directoryBlocks = emptySet()
            directoryPage = 0
            directoryCursor = null
            directoryHasMore = false
            directoryError = ""
            directoryEmptyPages = 0
        }
        if (tab == "Web") {
            query = clean
            selectedTab = "Web"
            hasSearched = true
            focusManager.clearFocus()
            suggestions = emptyList()
            if (!append) {
                searchGeneration += 1
                FeedEngagement.record(context, "search", "", clean, topic = "web")
                history = FeedEngagement.searchHistory(context)
            }
            if (!webSearchConfigured()) {
                loading = false
                directoryHasMore = false
                directoryError = "Video search unavailable."
                status = ""
                return
            }
            loadVideoDirectory(clean, tab, append)
            return
        }
        val candidateAddress = if (clean.startsWith("http://", true) || clean.startsWith("https://", true)) {
            clean
        } else {
            "https://$clean"
        }
        val parsed = runCatching { Uri.parse(candidateAddress) }.getOrNull()
        val host = parsed?.host.orEmpty().lowercase().removePrefix("www.")
        val validDomain = Regex("^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\\.)+[a-z]{2,63}$")
            .matches(host)
        val webAddress = parsed != null &&
            (parsed.scheme.equals("http", true) || parsed.scheme.equals("https", true)) &&
            validDomain && !clean.any { it.isWhitespace() }
        if (webAddress) {
            clearVideoPreview()
            if (isDirectMediaPageUrl(candidateAddress)) {
                context.startActivity(Intent(context, SearchActivity::class.java).apply {
                    putExtra(SearchActivity.EXTRA_ANALYZE_URL, candidateAddress)
                })
            } else {
                context.startActivity(Intent(context, BrowserActivity::class.java).apply {
                    putExtra(BrowserActivity.EXTRA_START_URL, candidateAddress)
                })
            }
            return
        }
        query = clean
        selectedTab = tab
        hasSearched = true
        focusManager.clearFocus()
        suggestions = emptyList()
        if (!append && attempt == 0) {
            searchGeneration += 1
            page = 0
            globalCursor = null
            globalResults = emptyList()
            musicContinuation = "{}"
            hasMore = false
            consecutiveEmptyPages = 0
            results = emptyList()
            playlists = emptyList()
            selectedProvider = "All providers"
            FeedEngagement.record(context, "search", "", clean, topic = tab.lowercase())
            history = FeedEngagement.searchHistory(context)
        }
        val requestId = searchGeneration
        loading = true
        status = if (append) "Loading more results…" else "Searching across platforms…"

        // Address handling above must finish before dispatching a search.
        // Local retries and pagination never restart the submitted query.
        if (IndexedVideoResults.submitAlongside(tab, webSearchConfigured(), append, attempt)) {
            loadVideoDirectory(clean, tab, append = false)
        }

        // Playlist discovery has an independent deadline. The video-search
        // first-paint window used to cancel slower YouTube playlist parsing.
        if (tab in setOf("All", "Playlists")) {
            val playlistPage = if (append) page + 1 else 0
            scope.launch {
                val playlistPayload = withContext(Dispatchers.IO) {
                    runCatching {
                        ensureVidzapPython(context)
                        Python.getInstance().getModule("feed_bridge")
                            .callAttr("search_playlists", clean, 8, playlistPage).toString()
                    }.getOrNull()
                }
                if (requestId == searchGeneration && query.trim() == clean && selectedTab == tab &&
                    !playlistPayload.isNullOrBlank()
                ) {
                    runCatching {
                        val payload = JSONObject(playlistPayload)
                        val array = payload.optJSONArray("playlists") ?: JSONArray()
                        val discovered = buildList {
                            for (index in 0 until array.length()) {
                                val item = array.optJSONObject(index) ?: continue
                                val url = item.optString("url")
                                if (!url.startsWith("https://") && !url.startsWith("http://")) continue
                                add(DiscoveryPlaylistResult(
                                    item.optString("id", url),
                                    item.optString("title", "Playlist"),
                                    url,
                                    item.optString("thumbnail"),
                                    item.optString("uploader"),
                                    item.optInt("playlist_count"),
                                    item.optString("platform", "YouTube")
                                ))
                            }
                        }
                        playlists = (playlists + discovered).distinctBy { it.url }
                        if (discovered.isNotEmpty() && results.isEmpty()) status = "Playlists found"
                    }.onFailure {
                        android.util.Log.w("MobsterSearch", "Playlist results could not be parsed", it)
                    }
                }
            }
        }

        // The authenticated global provider is supplemental: local discovery
        // continues independently and remains usable if the server or its
        // provider quota is unavailable.
        if (signedInUid != null && tab != "Shorts" && tab != "Music" &&
            !(webSearchConfigured() && IndexedVideoResults.mixed(tab)) &&
            (!append || globalCursor != null)
        ) {
            val expectedUid = signedInUid
            val cursor = if (append) globalCursor else null
            scope.launch {
                val globalPage = runCatching {
                    val locale = java.util.Locale.getDefault()
                    val region = locale.country.uppercase()
                        .takeIf { it.matches(Regex("[A-Z]{2}")) } ?: "IN"
                    MobsterApi.discoverVideos(
                        clean,
                        cursor = cursor,
                        limit = 20,
                        regionCode = region,
                        language = locale.language.takeIf { it.matches(Regex("[a-zA-Z]{2,3}")) },
                        expectedUid = expectedUid
                    )
                }.getOrNull() ?: return@launch

                if (requestId != searchGeneration ||
                    query.trim() != clean ||
                    selectedTab != tab ||
                    FirebaseAuth.getInstance().currentUser?.takeUnless { it.isAnonymous }?.uid != expectedUid
                ) return@launch

                globalCursor = globalPage.nextCursor
                val discovered = globalPage.items
                    .filter { tab != "Live" || it.liveState == "live" }
                    .map { item ->
                        DiscoverySearchResult(
                            id = item.providerContentId,
                            title = item.title,
                            url = item.canonicalUrl,
                            thumbnail = item.thumbnailUrl,
                            uploader = item.creatorName,
                            duration = 0,
                            platform = when (item.providerId) {
                                "internet_archive" -> "Internet Archive"
                                else -> "YouTube"
                            },
                            channelId = item.creatorId,
                            isLive = item.liveState == "live",
                            liveStatus = item.liveState
                        )
                    }
                globalResults = (globalResults + discovered).distinctBy { it.url }
                results = (results + discovered).distinctBy { it.url }
                hasMore = hasMore || globalCursor != null
                if (discovered.isNotEmpty()) status = "${results.size} results"
            }
        }

        scope.launch {
            try {
                val raw = withContext(Dispatchers.IO) {
                    ensureVidzapPython(context)
                    // Discovery must not wait for optional cloud engagement delivery.
                val profile = FeedEngagement.profile(context)
                    profile.put("seen_urls", JSONArray(results.map { it.url }))
                    val bridge = Python.getInstance().getModule("feed_bridge")
                    if (tab == "Music") bridge.callAttr("search_videos", clean, 24, if (append) page + 1 else 0,
                        profile.toString(), "music", musicContinuation).toString()
                    else bridge.callAttr("search_videos", clean, 24, if (append) page + 1 else 0,
                        profile.toString(), surfaceFor(tab)).toString()
                }
                if (requestId != searchGeneration) return@launch
                val json = JSONObject(raw)
                page = if (append) page + 1 else 0
                if (tab == "Music") musicContinuation = json.optJSONObject("providerContinuation")?.toString() ?: musicContinuation
                if (!json.optBoolean("ok")) {
                    val combined = (if (append) results else emptyList()) + globalResults
                    results = combined.distinctBy { it.url }
                    hasMore = json.optBoolean("has_more", false) || globalCursor != null
                    status = when {
                        results.isNotEmpty() -> "${results.size} results"
                        playlists.isNotEmpty() -> "${playlists.size} playlists found"
                        hasMore -> "Search source is temporarily unavailable…"
                        else -> json.optString("error", "No results found. Try another search.")
                    }
                    if (json.optBoolean("retryable") && attempt < 3) {
                        scope.launch {
                            delay(700L * (attempt + 1))
                            while (loading && requestId == searchGeneration) delay(100)
                            if (requestId == searchGeneration && query.trim() == clean && selectedTab == tab) {
                                runSearch(clean, tab, append = append, attempt = attempt + 1)
                            }
                        }
                    } else if (hasMore && consecutiveEmptyPages < 3) {
                        consecutiveEmptyPages += 1
                        val retryNumber = consecutiveEmptyPages
                        scope.launch {
                            delay(300L * retryNumber)
                            while (loading && query.trim() == clean && selectedTab == tab) delay(100)
                            if (requestId == searchGeneration && query.trim() == clean && selectedTab == tab && hasMore) {
                                runSearch(clean, tab, append = true)
                            }
                        }
                    }
                } else {
                    val playlistArray = json.optJSONArray("playlists") ?: JSONArray()
                    val foundPlaylists = buildList {
                        if (tab !in setOf("All", "Playlists")) return@buildList
                        for (index in 0 until playlistArray.length()) {
                            val item = playlistArray.optJSONObject(index) ?: continue
                            val url = item.optString("url")
                            if (!url.startsWith("https://") && !url.startsWith("http://")) continue
                            add(DiscoveryPlaylistResult(
                                item.optString("id", url),
                                item.optString("title", "Playlist"),
                                url,
                                item.optString("thumbnail"),
                                item.optString("uploader"),
                                item.optInt("playlist_count"),
                                item.optString("platform", "YouTube")
                            ))
                        }
                    }
                    playlists = (playlists + foundPlaylists).distinctBy { it.url }
                    val array = json.optJSONArray("videos") ?: JSONArray()
                    val found = buildList {
                        for (index in 0 until array.length()) {
                            val item = array.optJSONObject(index) ?: continue
                            val url = item.optString("url")
                            if (!url.startsWith("https://") && !url.startsWith("http://")) continue
                            if (tab == "Music" && (!item.optBoolean("music_track") ||
                                    item.optBoolean("is_live") ||
                                    MobsterPlaybackRouter.youtubeVideoId(url) != null)) continue
                            add(DiscoverySearchResult(
                                item.optString("id", url),
                                item.optString("title", "Video"),
                                url,
                                item.optString("thumbnail"),
                                item.optString("uploader"),
                                item.optInt("duration"),
                                item.optString("platform", "Video"),
                                item.optLong("view_count"),
                                item.optLong("like_count"),
                                item.optLong("channel_follower_count"),
                                item.optString("channel_id"),
                                item.optString("channel_url"),
                                item.optString("creator_avatar"),
                                item.optBoolean("is_live"),
                                item.optString("live_status"),
                                item.optInt("width"),
                                item.optInt("height"),
                                item.optString("artist"),
                                item.optString("album"),
                                item.optString("genre")
                            ))
                        }
                    }
                    val combinedFound = found + globalResults
                    results = (if (append) results + combinedFound else combinedFound).distinctBy { it.url }
                    val sourceHasMore = json.optBoolean("has_more", false)
                    hasMore = sourceHasMore || globalCursor != null
                    status = when {
                        results.isNotEmpty() -> "${results.size} results"
                        playlists.isNotEmpty() -> "${playlists.size} playlists found"
                        sourceHasMore -> "No matches in this batch · checking more sources…"
                        else -> "No results found. Try a different phrase."
                    }
                    if (combinedFound.isEmpty() && foundPlaylists.isEmpty() && hasMore && consecutiveEmptyPages < 3) {
                        consecutiveEmptyPages += 1
                        val retryNumber = consecutiveEmptyPages
                        scope.launch {
                            delay(300L * retryNumber)
                            while (loading && query.trim() == clean && selectedTab == tab) delay(100)
                            if (requestId == searchGeneration && query.trim() == clean && selectedTab == tab && hasMore) {
                                runSearch(clean, tab, append = true)
                            }
                        }
                    } else if (combinedFound.isNotEmpty() || foundPlaylists.isNotEmpty()) {
                        consecutiveEmptyPages = 0
                    }
                }
            } catch (cancelled: kotlinx.coroutines.CancellationException) {
                throw cancelled
            } catch (error: Exception) {
                if (requestId == searchGeneration) {
                    status = if (results.isNotEmpty()) "${results.size} results · refreshing sources…" else "Search failed · retrying…"
                    android.util.Log.e("MobsterSearch", "Discovery search failed", error)
                    if (attempt < 2) {
                        scope.launch {
                            delay(900L * (attempt + 1))
                            while (loading && requestId == searchGeneration) delay(100)
                            if (requestId == searchGeneration && query.trim() == clean && selectedTab == tab) {
                                runSearch(clean, tab, append = append, attempt = attempt + 1)
                            }
                        }
                    }
                }
            } finally {
                if (requestId == searchGeneration) loading = false
            }
        }
    }

    LaunchedEffect(videoSearchOwner) {
        history = FeedEngagement.searchHistory(context)
        suggestions = emptyList()
        if (previousOwner != videoSearchOwner) {
            clearVideoPreview()
            directoryJob?.cancel()
            previousOwner = videoSearchOwner
            if (selectedTab == "Web" || IndexedVideoResults.mixed(selectedTab)) {
                results = emptyList()
                globalResults = emptyList()
                playlists = emptyList()
                hasMore = false
                query = ""
                hasSearched = false
                status = ""
            }
        }
    }

    // Use already displayed public results and recent queries immediately,
    // even when the independent Web search service is not connected.
    // Do not persist a second copy of history or fetch full media per keystroke.
    LaunchedEffect(hasSearched, selectedTab, results, playlists, directoryResults) {
        if (hasSearched) {
            val titles = when (selectedTab) {
                "Web" -> directoryResults.map { it.title }
                "Playlists" -> playlists.map { it.title }
                "All" -> results.map { it.title } + playlists.map { it.title }
                else -> results.map { it.title }
            }.map { it.trim().take(120) }.filter { it.length >= 2 }
            if (titles.isNotEmpty()) {
                suggestionTitles = suggestionTitles + (selectedTab to
                    (titles + suggestionTitles[selectedTab].orEmpty())
                        .distinctBy { it.lowercase(java.util.Locale.ROOT) }.take(64))
            }
        }
    }
    LaunchedEffect(query, hasSearched, history, selectedTab, suggestionTitles) {
        val prefix = query.trim()
        suggestions = emptyList()
        if (hasSearched || prefix.isEmpty()) return@LaunchedEffect
        fun matching(values: List<String>): List<String> = values.asSequence()
            .map { it.trim().replace(Regex("\\s+"), " ") }
            .filter { it.length in 2..120 && !it.equals(prefix, ignoreCase = true) &&
                (it.startsWith(prefix, ignoreCase = true) ||
                    it.split(Regex("\\s+")).any { word -> word.startsWith(prefix, ignoreCase = true) }) }
            .distinctBy { it.lowercase(java.util.Locale.ROOT) }.take(7).toList()
        val local = matching(history)
        suggestions = local
        if (prefix.length < 2 || prefix.length > 100) return@LaunchedEffect
        val cached = matching(suggestionTitles[selectedTab].orEmpty())
        suggestions = (local + cached).distinctBy { it.lowercase(java.util.Locale.ROOT) }.take(7)
        // Only Web suggestions use the web index. Never send video/music
        // prefixes to an unrelated external web provider.
        if (prefix.length < 3 || selectedTab != "Web" ||
            BuildConfig.MOBSTER_SEARCH_API_BASE_URL.isBlank()) return@LaunchedEffect
        delay(450)
        val titles = try {
            matching(searchMobsterVideoIndex(prefix, 0, suggestionsOnly = true).results.map { it.title })
        } catch (cancelled: kotlinx.coroutines.CancellationException) { throw cancelled }
        catch (_: Exception) { emptyList() }
        if (!hasSearched && query.trim() == prefix)
            suggestions = (local + cached + titles).distinctBy { it.lowercase(java.util.Locale.ROOT) }.take(7)
    }

    LaunchedEffect(defaultQuery) {
        if (defaultQuery.isNotBlank()) runSearch(defaultQuery)
        else { searchFocus.requestFocus(); keyboard?.show() }
    }

    BackHandler { clearVideoPreview(); onBack() }

    Box(Modifier.fillMaxSize().background(MaterialTheme.colorScheme.background)) {
    Column(
        Modifier.fillMaxSize().statusBarsPadding().nestedScroll(searchChromeScrollConnection)
    ) {
        AnimatedVisibility(
            visible = searchChromeVisible,
            enter = slideInVertically { -it },
            exit = slideOutVertically { -it }
        ) {
        Row(
            Modifier.fillMaxWidth().padding(start = MobsterSpacing.xxs, end = MobsterSpacing.sm, top = MobsterSpacing.xs, bottom = MobsterSpacing.xs).heightIn(min = MobsterTouchTarget.minimum),
            verticalAlignment = Alignment.CenterVertically
        ) {
            IconButton(onClick = onBack) {
                Icon(Icons.Outlined.ArrowBack, contentDescription = "Back")
            }
            TextField(
                value = query,
                onValueChange = {
                    if (it != query) {
                        directoryJob?.cancel()
                        searchGeneration++
                        loading = false
                        suggestions = emptyList()
                        query = it
                        hasSearched = false
                    }
                },
                modifier = Modifier.weight(1f).focusRequester(searchFocus),
                singleLine = true,
                shape = RoundedCornerShape(28.dp),
                colors = TextFieldDefaults.colors(
                    focusedContainerColor = MaterialTheme.colorScheme.surfaceVariant,
                    unfocusedContainerColor = MaterialTheme.colorScheme.surfaceVariant,
                    disabledContainerColor = MaterialTheme.colorScheme.surfaceVariant,
                    focusedIndicatorColor = Color.Transparent,
                    unfocusedIndicatorColor = Color.Transparent
                ),
                placeholder = { Text(if (initialTab == "Music") "Search music" else "Search Mobster", maxLines = 1) },
                leadingIcon = { Icon(Icons.Outlined.Search, contentDescription = null) },
                trailingIcon = {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        if (hasSearched && selectedTab != "Web") IconButton(
                            onClick = { showProviderFilters = true },
                            enabled = true
                        ) {
                            Icon(Icons.Outlined.Tune, contentDescription = "Filter results")
                        }
                        if (query.isNotBlank()) IconButton(onClick = {
                            directoryJob?.cancel()
                            searchGeneration++
                            loading = false
                            suggestions = emptyList()
                            query = ""
                            results = emptyList()
                            globalResults = emptyList()
                            globalCursor = null
                            playlists = emptyList()
                            hasMore = false
                            hasSearched = false
                        }) {
                            Icon(Icons.Outlined.Clear, contentDescription = "Clear search")
                        }
                    }
                },
                keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search),
                keyboardActions = KeyboardActions(onSearch = { runSearch(query) })
            )
        }
        }

        if (initialTab != "Music" && webSearchConfigured() && searchChromeVisible &&
            (selectedTab == "Web" || IndexedVideoResults.mixed(selectedTab))) {
            Text(
                "Video searches may share your search terms with external search providers.",
                modifier = Modifier.fillMaxWidth().padding(horizontal = MobsterSpacing.md),
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant
            )
        }

        if (suggestions.isNotEmpty() && !hasSearched) {
            Surface(
                modifier = Modifier.fillMaxWidth().padding(horizontal = MobsterSpacing.md),
                shape = RoundedCornerShape(MobsterCorners.card),
                color = MaterialTheme.colorScheme.surfaceVariant
            ) {
                Column {
                    suggestions.take(7).forEach { suggestion ->
                        Row(
                            Modifier.fillMaxWidth().heightIn(min = MobsterTouchTarget.minimum).clickable { runSearch(suggestion) }
                                .padding(horizontal = MobsterSpacing.md, vertical = MobsterSpacing.xs),
                            verticalAlignment = Alignment.CenterVertically
                        ) {
                            Icon(Icons.Outlined.Search, null, tint = MaterialTheme.colorScheme.onSurfaceVariant)
                            Text(suggestion, Modifier.padding(start = MobsterSpacing.sm), maxLines = 1,
                                overflow = TextOverflow.Ellipsis)
                        }
                    }
                }
            }
        }

        if (!hasSearched && suggestions.isEmpty() && query.isBlank()) {
            if (MobsterSearchAccountApi.available(videoSearchOwner)) {
                Row(Modifier.fillMaxWidth().padding(horizontal = MobsterSpacing.md),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.SpaceBetween) {
                    Text("Sync video search history", Modifier.weight(1f), style = MaterialTheme.typography.bodyMedium)
                    TextButton(enabled = !historyBusy, onClick = {
                        changeSyncedHistory(if (syncedHistory?.enabled == true) "disable" else "enable")
                    }) { Text(if (syncedHistory?.enabled == true) "Turn off" else "Turn on") }
                }
                if (historyError.isNotBlank()) Text(historyError,
                    Modifier.padding(horizontal = MobsterSpacing.md), style = MaterialTheme.typography.bodySmall)
                if (syncedHistory?.enabled == true) {
                    Row(Modifier.fillMaxWidth().padding(horizontal = MobsterSpacing.md),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.SpaceBetween) {
                        Text("Synced searches", style = MaterialTheme.typography.titleSmall)
                        TextButton(enabled = !historyBusy, onClick = { changeSyncedHistory("clear") }) { Text("Clear synced") }
                    }
                    syncedHistory?.queries.orEmpty().take(5).forEach { term ->
                        Text(term, Modifier.fillMaxWidth().clickable { runSearch(term,"Web") }
                            .padding(horizontal = MobsterSpacing.md, vertical = MobsterSpacing.sm),
                            maxLines = 1, overflow = TextOverflow.Ellipsis)
                    }
                }
            }
            if (history.isNotEmpty() && syncedHistory?.enabled != true) {
                Row(
                    Modifier.fillMaxWidth().padding(start = MobsterSpacing.md, end = MobsterSpacing.sm, top = MobsterSpacing.lg),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.SpaceBetween
                ) {
                    Text("Recent searches", style = MaterialTheme.typography.titleSmall,
                        fontWeight = FontWeight.SemiBold)
                    TextButton(onClick = {
                        history = FeedEngagement.clearSearchHistory(context)
                    }) { Text("Clear all") }
                }
                history.distinctBy { it.lowercase() }.take(5).forEach { term ->
                    Row(
                        Modifier.fillMaxWidth().heightIn(min = MobsterTouchTarget.minimum).clickable { runSearch(term) }
                            .padding(horizontal = MobsterSpacing.md, vertical = MobsterSpacing.xs),
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Icon(Icons.Outlined.History, null, tint = MaterialTheme.colorScheme.onSurfaceVariant)
                        Text(term, Modifier.weight(1f).padding(start = 12.dp), maxLines = 1,
                            overflow = TextOverflow.Ellipsis)
                        IconButton(onClick = { history = FeedEngagement.removeSearchHistory(context, term) }) {
                            Icon(Icons.Outlined.Clear, contentDescription = "Remove search")
                        }
                    }
                }
            }
        }

        // A Music-library search stays on the audio surface.
        if (initialTab != "Music") {
            AnimatedVisibility(
                visible = searchChromeVisible,
                enter = slideInVertically { -it },
                exit = slideOutVertically { -it }
            ) {
            Row(
                Modifier.fillMaxWidth().horizontalScroll(rememberScrollState())
                    .padding(horizontal = MobsterSpacing.sm, vertical = MobsterSpacing.xs),
                horizontalArrangement = Arrangement.spacedBy(8.dp)
            ) {
                listOf("All", "Movies", "Series", "Web", "Videos", "Playlists", "Music", "Shorts", "Live").forEach { tab ->
                    MobsterUnderlineTab(if (tab == "Web") "Web videos" else tab, selectedTab == tab) {
                            if (selectedTab != tab) {
                                if (tab == "Movies" || tab == "Series") {
                                    focusManager.clearFocus()
                                    context.startActivity(
                                        StremioCatalogueActivity.createIntent(
                                            context = context,
                                            type = if (tab == "Movies") "movie" else "series",
                                            query = query.trim()
                                        )
                                    )
                                } else if (hasSearched && query.isNotBlank()) {
                                    runSearch(query, tab)
                                } else {
                                    searchGeneration++
                                    selectedTab = tab
                                    loading = false
                                    suggestions = emptyList()
                                }
                            }
                        }
                }
            }
            }
        }

        if (selectedTab=="Live") {
            var showRooms by remember { mutableStateOf(false) }
            TextButton(onClick={ showRooms=true }) { Text("Live rooms") }
            if(showRooms) MobsterNativeLiveDiscovery(onDismiss={showRooms=false})
        }
        if (hasSearched) {
            val mixedSearch = IndexedVideoResults.mixed(selectedTab) && webSearchConfigured()
            val searchingVideos = loading || (mixedSearch && directoryBusy)
            val displayedRows = remember(selectedTab, directoryResults, results, directoryBlocks) {
                searchRows()
            }
            val visibleMedia = displayedRows.filter { item ->
                (selectedProvider == "All providers" || item.platform.equals(selectedProvider, ignoreCase = true)) &&
                    when (selectedTab) {
                        "Videos" -> !item.isLive && !isShortSearchResult(item)
                        "Live" -> item.isLive
                        "Shorts" -> !item.isLive && isShortSearchResult(item)
                        "Playlists" -> false
                        "Music" -> !item.isLive && MobsterPlaybackRouter.youtubeVideoId(item.url) == null
                        else -> true
                    }
            }
            val visibleNativeMusic = if (nativeMusicEnabled &&
                selectedProvider in setOf("All providers", "Mobster")) nativeMusicTracks else emptyList()
            val visiblePlaylists = if (selectedTab in setOf("All", "Playlists")) playlists.filter {
                selectedProvider == "All providers" || it.platform.equals(selectedProvider, ignoreCase = true)
            } else emptyList()
            if (searchingVideos && visibleMedia.isEmpty() && visiblePlaylists.isEmpty() &&
                (selectedTab != "Web" || directoryResults.isEmpty())) {
                Text("Searching…", Modifier.fillMaxWidth().padding(horizontal = MobsterSpacing.md, vertical = MobsterSpacing.xxs),
                    style = MaterialTheme.typography.labelMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            if (selectedTab == "Web") {
                val webListState = key(searchGeneration, videoSearchOwner) { rememberLazyListState() }
                MobsterAutomaticTail(webListState,searchGeneration,MobsterFeedLookahead.VIDEO_SEARCH,candidate = {
                    directoryCursor?.takeIf { !loading && directoryError.isBlank() &&
                        directoryHasMore && directoryPage < 100 }
                }) { cursor ->
                    if (!loading && directoryCursor == cursor && directoryError.isBlank() &&
                        directoryHasMore && directoryPage < 100) runSearch(query,"Web",append=true)
                }
                MobsterArtworkLookahead(!loading, searchGeneration, 640, 360) {
                    val last = webListState.layoutInfo.visibleItemsInfo.lastOrNull()?.index ?: -1
                    if (last < 0) emptyList() else MobsterArtworkBudget.upcoming(last, directoryResults.size, 4)
                        .map { directoryResults[it].thumbnail }
                }
                LaunchedEffect(webListState, activePreviewUrl, directoryResults) {
                    val url = activePreviewUrl ?: return@LaunchedEffect
                    val id = directoryResults.firstOrNull { it.url == url }?.id ?: return@LaunchedEffect
                    snapshotFlow { webListState.layoutInfo.visibleItemsInfo.map { it.key } }.collect { keys ->
                        if (keys.isNotEmpty() && id !in keys && activePreviewUrl == url) activePreviewUrl = null
                    }
                }
                LazyColumn(Modifier.weight(1f).fillMaxWidth(), state = webListState,
                    verticalArrangement = Arrangement.spacedBy(MobsterSpacing.sm)) {
                    if (directoryResults.isEmpty() && loading) items(3) {
                        Box(Modifier.fillMaxWidth().aspectRatio(16f / 9f).background(MaterialTheme.colorScheme.surfaceVariant))
                    }
                    items(directoryResults,key = { it.id }) { video ->
                        val item = indexedSearchItem(video)
                        SearchResultCard(
                            item = item,
                            active = activePreviewUrl == item.url && !VideoPresentation.active,
                            onPlay = { previewVideo(item) },
                            onExpand = { openMedia(item, attach = true, fullscreen = true) },
                            onClose = { clearVideoPreview() },
                            onDownload = null
                        )
                    }
                    if (loading && directoryResults.isNotEmpty()) item {
                        LinearProgressIndicator(Modifier.fillMaxWidth())
                    }
                    if (!loading && directoryError.isBlank() && directoryHasMore) item(key = "indexed-video-tail") {
                        LinearProgressIndicator(Modifier.fillMaxWidth())
                    }
                    if (!loading && (directoryError.isNotBlank() || (directoryResults.isEmpty() && !directoryHasMore))) item {
                        Column(Modifier.fillMaxWidth().padding(MobsterSpacing.md)) {
                            Text(directoryError.ifBlank { "No matching videos found" },
                                style = MaterialTheme.typography.bodyMedium)
                            TextButton(onClick = {
                                directoryEmptyPages = 0
                                directoryError = ""
                                runSearch(query,"Web",append = directoryHasMore && directoryCursor != null)
                            }) { Text("Retry") }
                        }
                    }
                }
            } else if (selectedTab == "Shorts") {
                val visibleShorts = visibleMedia
                LazyVerticalGrid(
                    columns = GridCells.Fixed(2),
                    modifier = Modifier.weight(1f).fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(MobsterSpacing.sm),
                    verticalArrangement = Arrangement.spacedBy(MobsterSpacing.md),
                    contentPadding = androidx.compose.foundation.layout.PaddingValues(
                        horizontal = MobsterSpacing.md, vertical = MobsterSpacing.sm
                    )
                ) {
                    if (visibleShorts.isEmpty() && loading) {
                        gridItems(List(6) { it }) { Box(Modifier.fillMaxWidth().height(270.dp).background(
                            MaterialTheme.colorScheme.surfaceVariant, RoundedCornerShape(MobsterCorners.card))) }
                    }
                    gridItems(visibleShorts, key = { it.url }) { item ->
                        ShortsSearchGridCard(item, onPlay = { openMedia(item) }, onDownload = { downloadMedia(item) })
                    }
                    item(span = { GridItemSpan(maxLineSpan) }) {
                        Column(Modifier.fillMaxWidth(), horizontalAlignment = Alignment.CenterHorizontally) {
                            if (loading && visibleShorts.isNotEmpty()) CircularProgressIndicator(Modifier.padding(16.dp).size(22.dp))
                            else if (!loading && visibleShorts.isEmpty()) {
                                Text("No Shorts found", style = MaterialTheme.typography.titleSmall)
                                TextButton(onClick = {
                                    if (selectedProvider != "All providers") selectedProvider = "All providers"
                                    else runSearch(query, selectedTab, append = hasMore)
                                }) { Text(if (selectedProvider != "All providers") "Reset filter" else if (hasMore) "Load more" else "Retry") }
                            } else if (!loading && hasMore) TextButton(onClick = { runSearch(query, selectedTab, append = true) }) {
                                Text("Load more")
                            }
                        }
                    }
                }
            } else {
                val resultListState = key(searchGeneration, selectedTab, nativeMusicOwner) { rememberLazyListState() }
                MobsterAutomaticTail(resultListState, searchGeneration, MobsterFeedLookahead.MUSIC,
                    candidate = { if (selectedTab == "Music" && hasMore && !loading) page else null }) {
                    runSearch(query, "Music", append = true)
                }
                if (mixedSearch) {
                    MobsterAutomaticTail(resultListState, searchGeneration, MobsterFeedLookahead.VIDEO_SEARCH,
                        candidate = {
                            directoryCursor?.takeIf { !directoryBusy && directoryError.isBlank() &&
                                directoryHasMore && directoryPage < 100 && selectedProvider == "All providers" }
                        }) { cursor ->
                        if (directoryCursor == cursor && !directoryBusy && directoryHasMore &&
                            directoryError.isBlank() && directoryPage < 100 && IndexedVideoResults.mixed(selectedTab)) {
                            loadVideoDirectory(query.trim(), selectedTab, append = true)
                        }
                    }
                }
                // Native rows precede external results. Prefetch relative to their own boundary,
                // rather than waiting for the end of the mixed-provider result list.
                LaunchedEffect(resultListState, nativeMusicEnabled, selectedProvider) {
                    if (!nativeMusicEnabled || selectedProvider !in setOf("All providers", "Mobster")) return@LaunchedEffect
                    snapshotFlow {
                        val visible = resultListState.layoutInfo.visibleItemsInfo
                        val count = nativeMusicTracks.size
                        val first = visible.firstOrNull()?.index ?: -1
                        val last = visible.lastOrNull()?.index ?: -1
                        nativeMusicCursor?.takeIf {
                            !nativeMusicBusy && !nativeMusicFailed &&
                                MobsterFeedLookahead.needsSectionPage(count, first, last, MobsterFeedLookahead.MUSIC)
                        }
                    }.collect { cursor ->
                        if (cursor != null && cursor == nativeMusicCursor && !nativeMusicBusy &&
                            !nativeMusicFailed && MobsterSession.accountId.value == nativeMusicOwner) {
                            nativeMusicBusy = true
                            nativeMusicRequest++
                        }
                    }
                }
                LaunchedEffect(resultListState, activePreviewUrl) {
                    val url = activePreviewUrl ?: return@LaunchedEffect
                    snapshotFlow { resultListState.layoutInfo.visibleItemsInfo.map { it.key } }.collect { keys ->
                        if (keys.isNotEmpty() && url !in keys && activePreviewUrl == url) activePreviewUrl = null
                    }
                }
                LazyColumn(
                    Modifier.weight(1f).fillMaxWidth(),
                    state = resultListState,
                    verticalArrangement = Arrangement.spacedBy(MobsterSpacing.sm),
                    contentPadding = androidx.compose.foundation.layout.PaddingValues(horizontal = if (selectedTab == "Music" || selectedTab == "Playlists") 8.dp else 0.dp, vertical = 8.dp)
                ) {
                    if (selectedTab == "Music" && nativeMusicEnabled &&
                        selectedProvider in setOf("All providers", "Mobster")) {
                        items(visibleNativeMusic, key = { "native-music:" + it.url }) { track ->
                            val item = DiscoverySearchResult(
                                id = track.url, title = track.title, url = track.url,
                                thumbnail = track.thumbnail, uploader = track.artist,
                                duration = 0, platform = "Mobster", artist = track.artist
                            )
                            MusicSearchTrackRow(item, onPlay = {
                                if (MobsterSession.accountId.value == nativeMusicOwner) {
                                    val index = nativeMusicTracks.indexOfFirst { it.url == track.url }
                                    if (index >= 0) launchMobsterAudioOrActivity(context,
                                        Intent(context, MobsterAudioPlayerActivity::class.java)
                                            .putExtra(VideoRequest.EXTRA_PLAYER_URL, track.url)
                                            .putExtra(VideoRequest.EXTRA_PLAYER_TITLE, track.title)
                                            .putExtra(VideoRequest.EXTRA_PLAYER_PLATFORM, "Mobster")
                                            .putExtra(VideoRequest.EXTRA_PLAYER_THUMBNAIL, track.thumbnail)
                                            .putExtra(MobsterAudioPlayerActivity.EXTRA_ARTIST, track.artist)
                                            .putExtra(MobsterAudioPlayerActivity.EXTRA_CREATOR_ID, track.channelId)
                                            .putExtra(MobsterAudioPlayerActivity.EXTRA_FEED_QUEUE,
                                                MobsterMusicFeedApi.encodeQueue(nativeMusicTracks.drop(index + 1)))
                                    )
                                }
                            }, onDownload = if (nativeMusicOwner != null && track.nativeDownloadAccount == nativeMusicOwner) {
                                { track.nativeDownloadAccount?.let { account ->
                                    scope.launch { NativeMusicDownload.enqueueWithFeedback(context, track, account) }
                                } }
                            } else null)
                        }
                        if (nativeMusicBusy || nativeMusicFailed || nativeMusicCursor != null) item(key = "native-music-tail") {
                            if (nativeMusicBusy) {
                                Row(Modifier.fillMaxWidth().padding(12.dp),
                                    horizontalArrangement = Arrangement.Center) {
                                    CircularProgressIndicator(Modifier.size(22.dp), strokeWidth = 2.dp)
                                }
                            } else if (nativeMusicFailed) TextButton(onClick = {
                                nativeMusicEmptyPages = 0
                                nativeMusicBusy = true
                                nativeMusicRequest++
                            }) { Text("Retry Mobster tracks") }
                            else Box(Modifier.fillMaxWidth().height(1.dp))
                        }
                    }
                    if (displayedRows.isEmpty() && searchingVideos && visibleNativeMusic.isEmpty()) {
                        items(5) {
                            Box(Modifier.fillMaxWidth().height(112.dp).background(
                                MaterialTheme.colorScheme.surfaceVariant, RoundedCornerShape(MobsterCorners.card)))
                        }
                    }
                    if (visibleMedia.isEmpty() && visiblePlaylists.isEmpty() && visibleNativeMusic.isEmpty() &&
                        !searchingVideos && !(nativeMusicEnabled && (nativeMusicBusy || nativeMusicFailed))) {
                        item {
                            Surface(
                                onClick = {
                                    if (selectedProvider != "All providers") selectedProvider = "All providers"
                                    else runSearch(query, selectedTab, append = hasMore)
                                },
                                modifier = Modifier.fillMaxWidth().heightIn(min = MobsterTouchTarget.minimum),
                                shape = RoundedCornerShape(MobsterCorners.card),
                                color = MaterialTheme.colorScheme.surfaceVariant
                            ) {
                                Column(Modifier.padding(MobsterSpacing.md), verticalArrangement = Arrangement.spacedBy(MobsterSpacing.xs)) {
                                    Text(if (selectedTab == "Music") "No playable audio tracks found" else "No results found", style = MaterialTheme.typography.titleMedium)
                                    Text(if (selectedProvider != "All providers") "Reset filter" else if (hasMore) "Load more results" else "Retry search",
                                        style = MaterialTheme.typography.labelLarge, color = MaterialTheme.colorScheme.primary)
                                }
                            }
                        }
                    }
                    items(
                        visiblePlaylists,
                        key = { "playlist:${it.url}" }
                    ) { playlist ->
                        Card(
                            modifier = Modifier.fillMaxWidth().clickable {
                                context.startActivity(Intent(context, SearchActivity::class.java).apply {
                                    putExtra(SearchActivity.EXTRA_ANALYZE_URL, playlist.url)
                                    putExtra(SearchActivity.EXTRA_TITLE, playlist.title)
                                })
                            },
                            shape = RoundedCornerShape(MobsterCorners.card),
                            colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.background)
                        ) {
                            Row(Modifier.fillMaxWidth().padding(MobsterSpacing.sm),
                                horizontalArrangement = Arrangement.spacedBy(MobsterSpacing.sm),
                                verticalAlignment = Alignment.CenterVertically) {
                                AsyncImage(model = playlist.thumbnail.ifBlank { null }, contentDescription = playlist.title,
                                    modifier = Modifier.size(width = 112.dp, height = 76.dp), contentScale = ContentScale.Crop)
                                Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                                    Text("PLAYLIST · ${playlist.platform}", style = MaterialTheme.typography.labelSmall,
                                        color = MaterialTheme.colorScheme.primary)
                                    Text(playlist.title, style = MaterialTheme.typography.titleSmall,
                                        fontWeight = FontWeight.SemiBold, maxLines = 2, overflow = TextOverflow.Ellipsis)
                                    Text("${playlist.uploader.ifBlank { playlist.platform }} · " +
                                        (if (playlist.videoCount > 0) "${playlist.videoCount} videos" else "Playlist"),
                                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                }
                            }
                        }
                    }
                    items(
                        visibleMedia,
                        key = { it.url }
                    ) { item ->
                        if (selectedTab == "Music") MusicSearchTrackRow(item, onPlay = { openMedia(item) }, onDownload = { downloadMedia(item) })
                        else SearchResultCard(
                            item = item,
                            active = activePreviewUrl == item.url && !VideoPresentation.active,
                            onPlay = { if (item.isLive) openMedia(item) else previewVideo(item) },
                            onExpand = { openMedia(item, attach = true, fullscreen = true) },
                            onClose = { clearVideoPreview() },
                            onDownload = if (item.sourcePageOnly) null else ({ downloadMedia(item) })
                        )
                    }
                    item {
                        if (searchingVideos && displayedRows.isNotEmpty()) {
                            Row(Modifier.fillMaxWidth().padding(16.dp), horizontalArrangement = Arrangement.Center) {
                                CircularProgressIndicator(Modifier.size(22.dp), strokeWidth = 2.dp)
                            }
                        } else if (hasMore && selectedTab != "Music") {
                            Surface(
                                onClick = { runSearch(query, selectedTab, append = true) },
                                modifier = Modifier.fillMaxWidth().heightIn(min = MobsterTouchTarget.minimum),
                                shape = RoundedCornerShape(MobsterCorners.control),
                                color = MaterialTheme.colorScheme.surfaceVariant
                            ) {
                                Text("Load more results", Modifier.padding(MobsterSpacing.md),
                                    color = MaterialTheme.colorScheme.primary)
                            }
                        }
                    }
                }
            }
        }
    }
        MobsterPlaybackMiniPlayer(
            modifier = Modifier.align(Alignment.BottomEnd),
            onOpen = { mediaUrl, title, artwork, audioOnly ->
                launchMobsterAudioOrActivity(context, (if (audioOnly) Intent(context, MobsterAudioPlayerActivity::class.java) else Intent(VideoRequest.ACTION)).apply {
                    putExtra(VideoRequest.EXTRA_PLAYER_URL, mediaUrl)
                    putExtra(VideoRequest.EXTRA_PLAYER_TITLE, title)
                    putExtra(VideoRequest.EXTRA_PLAYER_THUMBNAIL, artwork)
                    putExtra(VideoRequest.EXTRA_PLAYER_SURFACE, if (audioOnly) "music" else "home")
                })
            }
        )
    }
    if (showProviderFilters) {
        val providers = (searchRows().map { it.platform } + playlists.map { it.platform })
            .plus(if (nativeMusicEnabled) listOf("Mobster") else emptyList())
            .filter { it.isNotBlank() }.distinct().sorted()
        AlertDialog(
            onDismissRequest = { showProviderFilters = false },
            title = { Text("Filter search results") },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(MobsterSpacing.xs)) {
                    (listOf("All providers") + providers).forEach { provider ->
                        Row(
                            Modifier.fillMaxWidth().clickable { selectedProvider = provider },
                            verticalAlignment = Alignment.CenterVertically
                        ) {
                            androidx.compose.material3.RadioButton(
                                selected = selectedProvider == provider,
                                onClick = { selectedProvider = provider }
                            )
                            Text(provider)
                        }
                    }
                }
            },
            confirmButton = {
                TextButton(onClick = { showProviderFilters = false }) { Text("Apply") }
            },
            dismissButton = {
                TextButton(onClick = {
                    selectedProvider = "All providers"
                    showProviderFilters = false
                }) { Text("Reset") }
            }
        )
    }
    downloadTarget?.let { item ->
        val headers = org.json.JSONObject().apply {
            put("referer", item.url)
            put("user-agent", runCatching { android.webkit.WebSettings.getDefaultUserAgent(context) }.getOrDefault(""))
            android.webkit.CookieManager.getInstance().getCookie(item.url)?.takeIf { it.isNotBlank() }?.let {
                put("cookie", it)
            }
        }.toString()
        DownloadOptionsSheet(
            url = item.url,
            mediaTitle = item.title,
            thumbnailUrl = item.thumbnail,
            headersJson = headers,
            audioOnly = selectedTab == "Music",
            onDismiss = { downloadTarget = null }
        )
    }
}


@Composable
private fun ShortsSearchGridCard(
    item: DiscoverySearchResult,
    onPlay: () -> Unit,
    onDownload: () -> Unit
) {
    Column(verticalArrangement = Arrangement.spacedBy(7.dp)) {
        Card(
            modifier = Modifier.fillMaxWidth().clickable(onClick = onPlay),
            shape = RoundedCornerShape(MobsterCorners.card),
            colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.background)
        ) {
            Box(Modifier.fillMaxWidth().aspectRatio(0.58f)) {
                if (item.thumbnail.isNotBlank()) {
                    AsyncImage(model = item.thumbnail, contentDescription = item.title,
                        modifier = Modifier.fillMaxSize(), contentScale = ContentScale.Crop)
                } else {
                    Icon(Icons.Outlined.PlayArrow, null, Modifier.align(Alignment.Center).size(42.dp))
                }
                if (item.duration > 0) {
                    Surface(Modifier.align(Alignment.TopEnd).padding(7.dp),
                        color = Color.Black.copy(alpha = 0.72f), shape = RoundedCornerShape(6.dp)) {
                        Text(formatSearchDuration(item.duration), Modifier.padding(horizontal = 6.dp, vertical = 3.dp),
                            color = Color.White, style = MaterialTheme.typography.labelSmall)
                    }
                }
                Surface(
                    Modifier.align(Alignment.BottomStart).fillMaxWidth(),
                    color = Color.Black.copy(alpha = 0.72f),
                    shape = RoundedCornerShape(bottomStart = MobsterCorners.card, bottomEnd = MobsterCorners.card)
                ) {
                    Text(item.title, Modifier.padding(horizontal = 9.dp, vertical = 8.dp),
                        color = Color.White, style = MaterialTheme.typography.labelLarge,
                        maxLines = 2, overflow = TextOverflow.Ellipsis)
                }
            }
        }
        Row(verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(9.dp)) {
            if (item.creatorAvatar.isNotBlank()) {
                AsyncImage(model = item.creatorAvatar, contentDescription = "Creator avatar",
                    modifier = Modifier.size(36.dp).clip(CircleShape), contentScale = ContentScale.Crop)
            } else {
                Surface(modifier = Modifier.size(36.dp), shape = CircleShape,
                    color = MaterialTheme.colorScheme.surfaceVariant) {
                    Box(contentAlignment = Alignment.Center) {
                        Text(item.uploader.firstOrNull()?.uppercase() ?: "•",
                            style = MaterialTheme.typography.labelLarge)
                    }
                }
            }
            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                Text(item.uploader.ifBlank { item.platform }, style = MaterialTheme.typography.labelMedium,
                    maxLines = 1, overflow = TextOverflow.Ellipsis)
                Text(
                    buildList {
                        if (item.viewCount > 0) add("${formatSearchCount(item.viewCount)} views")
                        add(item.platform)
                    }.joinToString(" · "),
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    maxLines = 1, overflow = TextOverflow.Ellipsis
                )
                if (item.creatorFollowers > 0L) Text(
                    "${formatSearchCount(item.creatorFollowers)} ${if (item.platform.contains("youtube", true)) "subscribers" else "followers"}",
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant
                )
            }
            MobsterDiscussionAction(item.url, modifier = Modifier.size(38.dp))
            IconButton(onClick = onDownload, modifier = Modifier.size(38.dp)) {
                Icon(Icons.Outlined.Download, contentDescription = "Download Short",
                    tint = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        }
    }
}

private fun formatSearchCount(value: Long): String = when {
    value >= 1_000_000_000L -> String.format(java.util.Locale.US, "%.1fB", value / 1_000_000_000.0)
    value >= 1_000_000L -> String.format(java.util.Locale.US, "%.1fM", value / 1_000_000.0)
    value >= 1_000L -> String.format(java.util.Locale.US, "%.1fK", value / 1_000.0)
    else -> value.toString()
}

@Composable
private fun SearchResultCard(
    item: DiscoverySearchResult,
    onPlay: () -> Unit,
    onDownload: (() -> Unit)?,
    active: Boolean = false,
    onExpand: () -> Unit = onPlay,
    onClose: () -> Unit = {}
) {
    val context = LocalContext.current
    val aspect = if (item.width > 0 && item.height > 0)
        (item.width.toFloat() / item.height).coerceIn(.45f, 2.4f) else 16f / 9f
    Card(
        modifier = Modifier.fillMaxWidth(),
        shape = RoundedCornerShape(topStart = 0.dp, topEnd = 0.dp, bottomStart = MobsterCorners.card, bottomEnd = MobsterCorners.card),
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.background)
    ) {
        Column(Modifier.fillMaxWidth()) {
            Box(Modifier.fillMaxWidth().aspectRatio(aspect).clipToBounds().background(MaterialTheme.colorScheme.surfaceVariant)) {
                if (active) {
                    ResolvedMediaPlayer(pageUrl = item.url, mediaTitle = item.title,
                        requestHeadersJson = "{}", modifier = Modifier.fillMaxSize(),
                        thumbnailUrl = item.thumbnail, uploader = item.uploader, platform = item.platform,
                        recommendationSurface = "search", showPlayerMenu = false, attachActiveVideo = true,
                        onPlaybackStarted = { WatchHistoryStore.record(context, WatchHistoryEntry(
                            url = item.url, title = item.title, thumbnail = item.thumbnail,
                            uploader = item.uploader, platform = item.platform)) },
                        onToggleFullscreen = onExpand, onClosePlayer = onClose,
                        onDownload = { onDownload?.invoke() })
                } else {
                Box(Modifier.matchParentSize().clickable(onClick = onPlay)) {
                if (item.thumbnail.isNotBlank()) {
                    AsyncImage(model = item.thumbnail, contentDescription = item.title, modifier = Modifier.fillMaxSize(), contentScale = ContentScale.Crop)
                } else {
                    Icon(Icons.Outlined.PlayArrow, null, Modifier.align(Alignment.Center).size(52.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant)
                }
                 if (item.duration > 0) Surface(Modifier.align(Alignment.BottomEnd).padding(8.dp), color = Color.Black.copy(alpha = 0.78f), shape = RoundedCornerShape(5.dp)) {
                    Text(formatSearchDuration(item.duration), Modifier.padding(horizontal = 6.dp, vertical = 3.dp), color = Color.White, style = MaterialTheme.typography.labelSmall)
                }
                if (item.isLive) Surface(Modifier.align(Alignment.TopStart).padding(8.dp), color = MobsterPalette.BrandRed, shape = RoundedCornerShape(5.dp)) {
                    Text("LIVE", Modifier.padding(horizontal = 7.dp, vertical = 3.dp), color = Color.White, style = MaterialTheme.typography.labelSmall, fontWeight = FontWeight.Bold)
                }
                }
                }
            }
            Column(Modifier.fillMaxWidth().mobsterAmbientThumbnail(item.thumbnail)
                .padding(start = 16.dp, end = 8.dp, top = 12.dp, bottom = 8.dp),
                verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Text(item.title, style = MaterialTheme.typography.titleMedium, maxLines = 2, overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.clickable { if (active) onExpand() else onPlay() })
                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    if (item.creatorAvatar.isNotBlank()) AsyncImage(model = item.creatorAvatar, contentDescription = null,
                        modifier = Modifier.size(36.dp).clip(CircleShape), contentScale = ContentScale.Crop)
                    else Surface(Modifier.size(36.dp), shape = CircleShape, color = MaterialTheme.colorScheme.surfaceVariant) {
                        Box(contentAlignment = Alignment.Center) { Text(item.uploader.ifBlank { item.platform }.firstOrNull()?.uppercase() ?: "•") }
                    }
                    Column(Modifier.weight(1f)) {
                        Text(item.uploader.ifBlank { item.platform }, style = MaterialTheme.typography.bodyMedium, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        val metadata = buildList {
                            if (item.viewCount > 0) add("${formatSearchCount(item.viewCount)} views")
                            if (item.uploader.isNotBlank() && !item.uploader.equals(item.platform, true) && item.platform.isNotBlank()) add(item.platform)
                        }.joinToString(" · ")
                        if (metadata.isNotBlank()) Text(metadata, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    }
                    MobsterCreatorFollowAction(item.platform,item.channelId,item.channelUrl,item.uploader)
                    if (!item.isLive) MobsterDiscussionAction(item.url)
                    if (onDownload != null) IconButton(onClick = onDownload) { Icon(Icons.Outlined.Download, contentDescription = "Download") }
                }
            }
        }
    }
}

private fun formatSearchDuration(seconds: Int): String {
    val safe = seconds.coerceAtLeast(0)
    return "${safe / 60}:${(safe % 60).toString().padStart(2, '0')}"
}

@Composable
private fun MusicSearchTrackRow(item: DiscoverySearchResult, onPlay: () -> Unit, onDownload: (() -> Unit)?) {
    Row(Modifier.fillMaxWidth().clickable(onClick = onPlay).padding(horizontal = 12.dp, vertical = 8.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
        Surface(Modifier.size(64.dp), shape = RoundedCornerShape(8.dp), color = MaterialTheme.colorScheme.surfaceVariant) {
            if (item.thumbnail.isNotBlank()) AsyncImage(model = item.thumbnail, contentDescription = null,
                modifier = Modifier.fillMaxSize(), contentScale = ContentScale.Crop)
            else Box(contentAlignment = Alignment.Center) { Icon(Icons.Outlined.MusicNote, contentDescription = null) }
        }
        Column(Modifier.weight(1f)) {
            Text(item.title, style = MaterialTheme.typography.titleSmall, maxLines = 2, overflow = TextOverflow.Ellipsis)
            Text(item.artist.ifBlank { item.uploader.ifBlank { item.platform } } +
                (if (item.duration > 0) " · " + formatSearchDuration(item.duration) else ""),
                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
        MobsterCreatorFollowAction(item.platform,item.channelId,item.channelUrl,item.uploader.ifBlank { item.artist })
        if (MobsterMusicFeedApi.contentId(item.url) != null) {
            Text("Mobster", style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant)
        } else if (onDownload != null) IconButton(onClick = onDownload) { Icon(Icons.Outlined.Download, contentDescription = "Download track") }
    }
}
