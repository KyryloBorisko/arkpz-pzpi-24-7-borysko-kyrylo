package ua.edu.nure.pasture.network

import java.io.IOException
import java.net.HttpURLConnection
import java.net.URI
import java.net.URL
import java.net.URLEncoder
import java.util.Locale
import java.util.UUID
import javax.net.ssl.SSLException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONException
import org.json.JSONObject

enum class AuthProblem { ADDRESS, CREDENTIALS, UNAUTHORIZED, FORBIDDEN, NETWORK, SERVER, RESPONSE, STORAGE }
class AuthException(val problem: AuthProblem, val status: Int? = null) : Exception()
class UserProfile(val displayName: String, val id: UUID? = null)
class AccessToken(val value: String, val expiresIn: Long)

class ServerAddress private constructor(val origin: String) {
    companion object {
        fun parse(raw: String, emulatorHttp: Boolean): ServerAddress {
            val uri = try { URI(raw.trim()) } catch (_: Exception) {
                throw AuthException(AuthProblem.ADDRESS)
            }
            val scheme = uri.scheme?.lowercase(Locale.ROOT)
            val host = uri.host?.lowercase(Locale.ROOT)
            val httpAllowed = emulatorHttp && scheme == "http" && host == "10.0.2.2"
            if (host == null || (scheme != "https" && !httpAllowed) ||
                uri.rawUserInfo != null || uri.rawQuery != null || uri.rawFragment != null ||
                uri.rawPath !in listOf("", "/") || (uri.port != -1 && uri.port !in 1..65535) ||
                uri.rawAuthority !in listOf(host, "$host:${uri.port}", uri.host, "${uri.host}:${uri.port}")
            ) throw AuthException(AuthProblem.ADDRESS)
            val port = if (uri.port == -1 || (scheme == "https" && uri.port == 443)) "" else ":${uri.port}"
            return ServerAddress("$scheme://$host$port")
        }
    }
}

class AuthApi(private val connect: (URL) -> HttpURLConnection = { it.openConnection() as HttpURLConnection }) {
    suspend fun login(server: ServerAddress, username: String, password: String): AccessToken {
        val form = "username=${encode(username)}&password=${encode(password)}"
        val body = request(server, "auth/token", form = form)
        val value = body.opt("access_token") as? String
        val expires = body.opt("expires_in")
        if (value == null || value.length !in 1..4096 || !value.matches(Regex("[A-Za-z0-9._~-]+")) ||
            !(body.opt("token_type") as? String).equals("bearer", ignoreCase = true) ||
            (expires !is Int && expires !is Long)
        ) throw AuthException(AuthProblem.RESPONSE)
        val seconds = (expires as Number).toLong()
        if (seconds !in 1..900) throw AuthException(AuthProblem.RESPONSE)
        return AccessToken(value, seconds)
    }

    suspend fun profile(server: ServerAddress, bearer: String): UserProfile {
        val body = request(server, "users/me", bearer = bearer)
        val name = body.opt("display_name") as? String
        if (name.isNullOrBlank()) throw AuthException(AuthProblem.RESPONSE)
        val id = (body.opt("id") as? String)?.let {
            try { UUID.fromString(it) } catch (_: IllegalArgumentException) { throw AuthException(AuthProblem.RESPONSE) }
        }
        return UserProfile(name, id)
    }

    internal suspend fun get(server: ServerAddress, route: String, bearer: String, query: Map<String, String>): JSONObject {
        val suffix = query.entries.joinToString("&") { (key, value) -> "${encode(key)}=${encode(value)}" }
        val path = if (suffix.isEmpty()) route else "$route?$suffix"
        return request(server, path, bearer = bearer, maxBytes = 2 * 1024 * 1024)
    }

    private suspend fun request(server: ServerAddress, route: String, form: String? = null, bearer: String? = null,
                                maxBytes: Int = 65536): JSONObject =
        json(exchange(server, route, bearer, if (form == null) "GET" else "POST",
            form?.toByteArray(Charsets.UTF_8), "application/x-www-form-urlencoded", maxBytes = maxBytes,
            login = form != null))

    internal suspend fun write(server: ServerAddress, route: String, bearer: String, method: String,
                               body: ByteArray, type: String, version: Int? = null, maxBytes: Int = 65536): JSONObject =
        json(exchange(server, route, bearer, method, body, type, version, maxBytes = maxBytes))

    internal suspend fun photo(server: ServerAddress, route: String, bearer: String, maxBytes: Int): ByteArray =
        exchange(server, route, bearer, "GET", maxBytes = maxBytes, accept = "image/jpeg, image/png")

    private fun json(bytes: ByteArray): JSONObject = try {
        JSONObject(bytes.toString(Charsets.UTF_8))
    } catch (_: JSONException) { throw AuthException(AuthProblem.RESPONSE) }

    private suspend fun exchange(
        server: ServerAddress, route: String, bearer: String?, method: String,
        body: ByteArray? = null, type: String? = null, version: Int? = null,
        maxBytes: Int = 65536, login: Boolean = false, accept: String = "application/json",
    ): ByteArray = withContext(Dispatchers.IO) {
        try {
            val connection = connect(URL("${server.origin}/api/v1/$route"))
            try {
                connection.instanceFollowRedirects = false
                connection.useCaches = false
                connection.connectTimeout = 8000
                connection.readTimeout = 8000
                connection.requestMethod = method
                connection.setRequestProperty("Accept", accept)
                bearer?.let { connection.setRequestProperty("Authorization", "Bearer $it") }
                version?.let { connection.setRequestProperty("If-Match", "\"$it\"") }
                if (body != null) {
                    connection.doOutput = true
                    connection.setFixedLengthStreamingMode(body.size)
                    connection.setRequestProperty("Content-Type", type)
                    connection.outputStream.use { it.write(body) }
                }
                when (val status = connection.responseCode) {
                    200, 201 -> Unit
                    401 -> throw AuthException(if (login) AuthProblem.CREDENTIALS else AuthProblem.UNAUTHORIZED, status)
                    403 -> throw AuthException(AuthProblem.FORBIDDEN, status)
                    else -> throw AuthException(AuthProblem.SERVER, status)
                }
                connection.inputStream.use { input ->
                    val output = java.io.ByteArrayOutputStream()
                    val buffer = ByteArray(8192)
                    while (true) {
                        val size = input.read(buffer)
                        if (size < 0) break
                        if (output.size() + size > maxBytes) throw AuthException(AuthProblem.RESPONSE)
                        output.write(buffer, 0, size)
                    }
                    output.toByteArray()
                }
            } finally { connection.disconnect() }
        } catch (_: SSLException) {
            throw AuthException(AuthProblem.SERVER)
        } catch (_: IOException) {
            throw AuthException(AuthProblem.NETWORK)
        }
    }

    private fun encode(value: String) = URLEncoder.encode(value, "UTF-8")
}
