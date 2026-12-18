package com.inzyhere.universalvideoextractor

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.AtomicFile
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.io.File
import java.security.KeyStore
import java.time.Instant
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec
import java.io.IOException
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.suspendCancellableCoroutine
import okhttp3.Call
import okhttp3.Callback
import okhttp3.Dispatcher
import okhttp3.MediaType
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response
import okio.BufferedSink

internal class AccountError(val status: Int, message: String, val code: String? = null) : Exception(message)

internal object MobsterSession {
    private const val keyAlias = "mobster-account-session-v1"
    private lateinit var file: AtomicFile
    private val lock = Mutex()
    private val readFence = AccountReadFence()
    private val readFlights = AccountReadFlights()
    private var session: JSONObject? = null
    private val owner = MutableStateFlow<String?>(null)
    val accountId = owner.asStateFlow()
    // Changes on accept/forget, not ordinary token rotation. One source of truth.
    val sessionGeneration = readFence.sessionGeneration

    fun initialize(context: Context) {
        MobsterNativePush.initialize(context)
        file = AtomicFile(File(context.noBackupFilesDir, "mobster-account-v1"))
        MobsterNativeEngagement.initialize(context)
        if (!file.baseFile.exists()) {
            MobsterNativeEngagement.bind(null)
            MobsterNativePush.invalidate()
            return
        }
        try {
            val encrypted = file.readFully()
            val cipher = Cipher.getInstance("AES/GCM/NoPadding")
            cipher.init(Cipher.DECRYPT_MODE, key(), GCMParameterSpec(128, encrypted.copyOfRange(0, 12)))
            val saved = JSONObject(cipher.doFinal(encrypted, 12, encrypted.size - 12).toString(Charsets.UTF_8))
            if (BuildConfig.MOBSTER_ACCOUNT_API_URL.isNotBlank() &&
                saved.getString("origin") == BuildConfig.MOBSTER_ACCOUNT_API_URL) {
                val id = validate(saved)
                session = saved
                MobsterNativeEngagement.bind(id)
                owner.value = id
                MobsterNativePush.restore(id)
            } else forget()
        } catch (_: Exception) {
            forget()
        }
    }

    private fun key(): SecretKey {
        val store = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        (store.getKey(keyAlias, null) as? SecretKey)?.let { return it }
        val generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore")
        generator.init(KeyGenParameterSpec.Builder(keyAlias, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM).setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).build())
        return generator.generateKey()
    }

    private fun validate(value: JSONObject): String {
        require(value.getString("accessToken").isNotBlank())
        require(value.getString("refreshToken").isNotBlank())
        val rawId = value.getString("accountId")
        val id = java.util.UUID.fromString(rawId).toString()
        require(rawId == id)
        Instant.parse(value.getString("expiresAt"))
        Instant.parse(value.getString("refreshExpiresAt"))
        return id
    }

    private fun save(value: JSONObject) {
        val id = validate(value)
        value.put("origin", BuildConfig.MOBSTER_ACCOUNT_API_URL)
        val cipher = Cipher.getInstance("AES/GCM/NoPadding").apply { init(Cipher.ENCRYPT_MODE, key()) }
        val bytes = cipher.iv + cipher.doFinal(value.toString().toByteArray(Charsets.UTF_8))
        val stream = file.startWrite()
        try {
            stream.write(bytes)
            file.finishWrite(stream)
        } catch (failure: Exception) {
            file.failWrite(stream)
            throw failure
        }
        session = value
        readFence.credentialChanged()
        MobsterNativeEngagement.bind(id)
        owner.value = id
    }

    private fun forget() {
        readFence.sessionChanged()
        MobsterNativePush.invalidate()
        file.delete()
        session = null
        MobsterNativeEngagement.bind(null)
        owner.value = null
    }

    suspend fun accept(value: JSONObject) = withContext(Dispatchers.IO) {
        lock.withLock {
            readFence.sessionChanged()
            MobsterNativePush.invalidate()
            save(value)
            MobsterNativePush.schedule(followUp = true)
        }
    }

    // All timeout variants share one connection pool and dispatcher. Do not
    // enable redirects, HTTP disk caching, or replay of account mutations.
    private val httpClient by lazy {
        OkHttpClient.Builder()
            .dispatcher(Dispatcher().apply { maxRequests = 32; maxRequestsPerHost = 8 })
            .followRedirects(false).followSslRedirects(false)
            .retryOnConnectionFailure(false)
            .connectTimeout(15, TimeUnit.SECONDS)
            .readTimeout(20, TimeUnit.SECONDS)
            .writeTimeout(20, TimeUnit.SECONDS)
            .build()
    }
    private val storageClient by lazy {
        httpClient.newBuilder().readTimeout(60, TimeUnit.SECONDS)
            .writeTimeout(60, TimeUnit.SECONDS).build()
    }
    private val uploadClient by lazy {
        httpClient.newBuilder().readTimeout(180, TimeUnit.SECONDS)
            .writeTimeout(180, TimeUnit.SECONDS).build()
    }

    // A one-shot body prevents protocol-level retries of state-changing requests,
    // even for an otherwise repeatable byte array (e.g. HTTP 503 Retry-After: 0).
    private fun oneShot(delegate: RequestBody): RequestBody = object : RequestBody() {
        override fun contentType(): MediaType? = delegate.contentType()
        override fun contentLength(): Long = delegate.contentLength()
        override fun writeTo(sink: BufferedSink) = delegate.writeTo(sink)
        override fun isOneShot(): Boolean = true
    }

    suspend fun call(method: String, path: String, body: JSONObject? = null, token: String? = null,
                     idempotencyKey: String? = null, feedSession: String? = null,
                     chunk: ByteArray? = null, part: Int = 0): JSONObject =
        withContext(Dispatchers.IO) {
            val origin = BuildConfig.MOBSTER_ACCOUNT_API_URL
            if (origin.isBlank()) throw AccountError(503, "Account service is not connected in this build.")
            val client = when {
                path == "/community/comment-media" || chunk != null || (path.startsWith("/me/storage/uploads/") && path.endsWith("/publish")) -> uploadClient
                method == "POST" && path.startsWith("/uploads/") && path.endsWith("/finalize") -> uploadClient
                path.startsWith("/me/storage/") || path == "/me/uploads/policy" -> storageClient
                else -> httpClient
            }
            val request = Request.Builder().url(origin + "/v1" + path)
                .header("Accept", "application/json")
            if (method=="GET" && (path=="/feed" || path.startsWith("/feed?"))) {
                java.util.Locale.getDefault().language.takeIf { it.matches(Regex("[a-z]{2,3}")) && it!="und" }
                    ?.let { request.header("Accept-Language",it) }
            }
            token?.let { request.header("Authorization", "Bearer " + it) }
            idempotencyKey?.let { request.header("Idempotency-Key", it) }
            feedSession?.let { request.header("X-Feed-Session", it) }
            val payload = when {
                chunk != null -> {
                    require(body == null && part > 0 && method == "POST" && path.endsWith("/chunk"))
                    request.header("X-Part-Number", part.toString())
                    chunk.toRequestBody("application/octet-stream".toMediaType())
                }
                body != null -> {
                    val json = body.toString()
                    val bytes = (if (path == "/community/comment-media") json.replace("\\/","/")
                        else json).toByteArray(Charsets.UTF_8)
                    bytes.toRequestBody("application/json".toMediaType())
                }
                method !in setOf("GET","HEAD") -> ByteArray(0).toRequestBody(null)
                else -> null
            }
            val outgoing = request.method(method, payload?.let(::oneShot)).build()
            require(outgoing.url.isHttps && outgoing.url.username.isEmpty() && outgoing.url.password.isEmpty())
            suspendCancellableCoroutine { continuation ->
                val call = client.newCall(outgoing)
                continuation.invokeOnCancellation { call.cancel() }
                call.enqueue(object : Callback {
                    override fun onFailure(call: Call, e: IOException) {
                        continuation.resumeWith(Result.failure(e))
                    }

                    override fun onResponse(call: Call, response: Response) {
                        val result = try {
                            Result.success(response.use { incoming ->
                                val status = incoming.code
                                val data = incoming.body
                                if (status !in 200..299) {
                                    val error = runCatching {
                                        data?.let { AccountResponseLimits.read(it.byteStream(), it.contentLength(),
                                            AccountResponseLimits.ERROR_BYTES) }.orEmpty()
                                    }.getOrDefault("")
                                    val code = runCatching { JSONObject(error).optString("code") }.getOrNull()
                                    val message = when {
                                        code == "username_unavailable" -> "That username is taken."
                                        code == "credential_conflict" -> "Keep at least one sign-in method on your account."
                                        status == 401 -> "Please confirm your sign-in details and try again."
                                        status == 429 -> "Please wait a moment before trying again."
                                        status == 400 -> "Check your details and try again."
                                        else -> "Mobster accounts are unavailable. Please try again later."
                                    }
                                    throw AccountError(status, message, code)
                                }
                                val content = data ?: throw IOException("Empty account response")
                                JSONObject(AccountResponseLimits.read(content.byteStream(), content.contentLength(),
                                    AccountResponseLimits.successLimit(path)))
                            })
                        } catch (failure: Exception) {
                            Result.failure(failure)
                        }
                        continuation.resumeWith(result)
                    }
                })
            }
        }

    suspend fun authenticated(method: String, path: String, body: JSONObject? = null,
                              expectedId: String? = accountId.value,
                              idempotencyKey: String? = null, feedSession: String? = null,
                              chunk: ByteArray? = null, part: Int = 0,
                              requestGuard: (() -> Boolean)? = null): JSONObject = withContext(Dispatchers.IO) {
        if (parallelAccountRead(method,path) && body == null && idempotencyKey == null &&
            feedSession == null && chunk == null && requestGuard == null) {
            return@withContext readMetadata(path,expectedId)
        }
        // Serialize refresh and ordinary mutations; existing cloud transfers
        // remain outside the lock, fenced against account replacement.
        var transferStamp: AccountReadFence.Stamp? = null
        val transfer = path.startsWith("/me/storage/") || path == "/me/uploads/policy" || path == "/community/comment-media"
        val token = lock.withLock {
            if (requestGuard != null && !requestGuard()) throw AccountError(409, "Stale request", "stale_push_request")
            val requestedOwner = expectedId ?: throw AccountError(401, "Sign in to your Mobster account.")
            var saved = session?.takeIf { it.getString("accountId") == requestedOwner }
                ?: throw AccountError(401, "Sign in to your Mobster account.")
            if (Instant.parse(saved.getString("expiresAt")).isBefore(Instant.now().plusSeconds(30))) {
                // Refresh tokens are single-use. Once rotation begins, persist
                // the replacement before honoring UI cancellation, otherwise
                // navigating away can leave a consumed token on disk.
                saved = rotateAndSave(saved, requestedOwner)
            }
            if (requestGuard != null && !requestGuard()) throw AccountError(409, "Stale request", "stale_push_request")
            if (method != "GET" && method != "HEAD") readFence.mutationStarted()
            if (transfer) {
                transferStamp = readFence.stamp()
                return@withLock saved.getString("accessToken")
            }
            try {
                return@withContext call(method, path, body, saved.getString("accessToken"), idempotencyKey, feedSession)
            } catch (failure: AccountError) {
                if (failure.status == 401 && failure.code == "unauthorized") {
                    val renewed = rotateAndSave(saved, requestedOwner)
                    // Only replay safe reads; mutations must not be replayed implicitly.
                    if (method == "GET" || method == "HEAD") {
                        return@withContext call(method, path, body, renewed.getString("accessToken"), idempotencyKey, feedSession)
                    }
                }
                throw failure
            }
        }
        val stamp = requireNotNull(transferStamp)
        check(accountId.value == expectedId)
        try {
            val result = call(method, path, body, token, idempotencyKey, feedSession, chunk, part)
            lock.withLock {
                if (!readFence.sameSession(stamp) || accountId.value != expectedId) throw staleRead()
            }
            result
        } catch (failure: AccountError) {
            if (failure.status == 401 && failure.code == "unauthorized") lock.withLock {
                if (readFence.sameSession(stamp) && session?.optString("accessToken") == token) {
                    val current = requireNotNull(session)
                    rotateAndSave(current, current.getString("accountId"))
                }
            }
            throw failure
        } finally {
            // Invalidate overlapping snapshots without waiting for another
            // long network operation under the mutex on cancellation.
            if (method != "GET" && method != "HEAD") readFence.mutationStarted()
        }
    }

    private fun staleRead() = AccountError(409, "Account data changed. Refresh to retry.", "stale_read")

    private suspend fun readMetadata(path: String, expectedId: String?): JSONObject {
        val requestedOwner = expectedId ?: throw AccountError(401, "Sign in to your Mobster account.")
        // At most one replacement attempt, and only on proven token rotation
        // or a concurrent local mutation. Never replay a mutation or retry 429.
        var originalStamp: AccountReadFence.Stamp? = null
        repeat(2) {
            val (token, stamp) = lock.withLock {
                if (originalStamp?.let { !readFence.sameSession(it) } == true) throw staleRead()
                var saved = session?.takeIf { it.getString("accountId") == requestedOwner }
                    ?: throw AccountError(401, "Sign in to your Mobster account.")
                if (Instant.parse(saved.getString("expiresAt")).isBefore(Instant.now().plusSeconds(30))) {
                    saved = rotateAndSave(saved, requestedOwner)
                }
                saved.getString("accessToken") to readFence.stamp()
            }
            if (originalStamp == null) originalStamp = stamp
            val raw = try {
                readFlights.execute(AccountReadFlights.Key(stamp,path)) {
                    call("GET",path,token=token).toString()
                }
            } catch (failure: AccountError) {
                if (failure.status != 401 || failure.code != "unauthorized") throw failure
                lock.withLock {
                    if (!readFence.sameSession(stamp) || accountId.value != requestedOwner) throw staleRead()
                    if (session?.optString("accessToken") == token) {
                        if (it == 1) throw failure
                        rotateAndSave(requireNotNull(session), requestedOwner)
                    }
                }
                return@repeat
            }
            val fresh = lock.withLock {
                if (!readFence.sameSession(stamp) || accountId.value != requestedOwner) throw staleRead()
                readFence.sameData(stamp)
            }
            if (fresh) return JSONObject(raw)
        }
        throw staleRead()
    }

    /** Socket credentials stay in memory. Reuse the existing serialized, durable rotation. */
    suspend fun realtimeToken(expectedId: String, rejectedToken: String? = null): String =
        withContext(Dispatchers.IO) {
            lock.withLock {
                var saved = session?.takeIf { it.getString("accountId") == expectedId }
                    ?: throw AccountError(401, "Sign in to your Mobster account.")
                if (Instant.parse(saved.getString("expiresAt")).isBefore(Instant.now().plusSeconds(60)) ||
                    (rejectedToken != null && saved.getString("accessToken") == rejectedToken)) {
                    saved = rotateAndSave(saved, expectedId)
                }
                saved.getString("accessToken")
            }
        }

    private suspend fun rotateAndSave(previous: JSONObject, expectedId: String): JSONObject =
        withContext(NonCancellable) {
            val next = try {
                call("POST", "/auth/refresh", JSONObject().put("refreshToken", previous.getString("refreshToken")))
            } catch (failure: AccountError) {
                if (failure.status == 401) forget()
                throw failure
            }
            try {
                check(validate(next) == expectedId)
                save(next)
                next
            } catch (failure: Exception) {
                // The server may already have consumed the previous token.
                // Never retain it after a successful but unusable rotation.
                forget()
                throw failure
            }
        }

    suspend fun signOut() = withContext(Dispatchers.IO) {
        lock.withLock {
            MobsterNativePush.invalidate()
            try {
                session?.let { saved ->
                    var token = saved.getString("accessToken")
                    if (Instant.parse(saved.getString("expiresAt")).isBefore(Instant.now().plusSeconds(30))) {
                        token = rotateAndSave(saved, saved.getString("accountId")).getString("accessToken")
                    }
                    call("POST", "/auth/logout", JSONObject(), token)
                }
            } finally { forget() }
        }
    }

    suspend fun credentialsChanged() = withContext(Dispatchers.IO) { lock.withLock { forget() } }
}
