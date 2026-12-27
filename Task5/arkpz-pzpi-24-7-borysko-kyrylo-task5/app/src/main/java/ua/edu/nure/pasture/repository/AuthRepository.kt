package ua.edu.nure.pasture.repository

import java.util.UUID
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import ua.edu.nure.pasture.network.*
import ua.edu.nure.pasture.storage.*

class SignedIn(val profile: UserProfile, val remainingMillis: Long, internal val farms: FarmRepository)

class AuthRepository internal constructor(
    private val api: AuthApi,
    private val store: SessionStore,
    private val emulatorHttp: Boolean,
    private val local: ((String, UUID, Long) -> OfflineSession)? = null,
    private val clock: () -> Long = System::currentTimeMillis,
) {
    suspend fun address(): String = stored { store.address() }
    suspend fun saveAddress(raw: String): String {
        val origin = ServerAddress.parse(raw, emulatorHttp).origin
        stored { if (origin != store.address()) store.changeAddress(origin) }
        return origin
    }

    suspend fun login(origin: String, username: String, password: String): SignedIn {
        val server = ServerAddress.parse(origin, emulatorHttp)
        val started = clock()
        val token = api.login(server, username.trim(), password)
        val session = SavedSession(token.value, started + token.expiresIn * 1000)
        val signedIn = verify(server, session)
        stored { store.write(server.origin, session.verified(signedIn.profile)) }
        return signedIn
    }

    suspend fun restore(origin: String, offline: Boolean = false): SignedIn? {
        if (origin.isBlank()) return null
        val server = ServerAddress.parse(origin, emulatorHttp)
        val session = stored { store.read(server.origin) } ?: return null
        if (offline && local != null) {
            val id = session.userId?.let { UUID.fromString(it) } ?: return null
            val name = session.displayName ?: return null
            return signedIn(server, session, UserProfile(name, id), (session.deadline - clock()).coerceAtLeast(0))
        }
        if (session.deadline - clock() !in 1..900_000L) {
            logout()
            return null
        }
        return try {
            verify(server, session).also {
                if (session.userId == null && it.profile.id != null) stored { store.write(server.origin, session.verified(it.profile)) }
            }
        } catch (error: AuthException) {
            if (error.problem == AuthProblem.UNAUTHORIZED) logout()
            throw error
        }
    }

    suspend fun logout() = stored { store.clear() }

    private suspend fun verify(server: ServerAddress, session: SavedSession): SignedIn {
        val profile = api.profile(server, session.bearer)
        val remaining = session.deadline - clock()
        if (remaining !in 1..900_000L) throw AuthException(AuthProblem.UNAUTHORIZED)
        if (session.userId != null && profile.id?.toString() != session.userId) throw AuthException(AuthProblem.UNAUTHORIZED)
        return signedIn(server, session, profile, remaining)
    }

    private fun signedIn(server: ServerAddress, session: SavedSession, profile: UserProfile, remaining: Long): SignedIn {
        val offline = local?.invoke(server.origin, profile.id ?: throw AuthException(AuthProblem.RESPONSE), session.deadline)
        return SignedIn(profile, remaining, FarmRepository(api, server, session.bearer, offline))
    }

    private fun SavedSession.verified(profile: UserProfile) =
        SavedSession(bearer, deadline, profile.id?.toString(), profile.displayName)

    private suspend fun <T> stored(operation: () -> T) = withContext(Dispatchers.IO) {
        try { operation() } catch (stop: CancellationException) { throw stop } catch (_: Exception) { throw AuthException(AuthProblem.STORAGE) }
    }
}
