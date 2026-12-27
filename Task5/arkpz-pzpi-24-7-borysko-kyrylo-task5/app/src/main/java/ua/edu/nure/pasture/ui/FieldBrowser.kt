package ua.edu.nure.pasture.ui

import java.util.UUID
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch
import kotlinx.coroutines.flow.asStateFlow
import org.json.JSONObject
import ua.edu.nure.pasture.storage.PendingOperation
import ua.edu.nure.pasture.network.*
import ua.edu.nure.pasture.repository.*

internal enum class FieldPage { Inspections, Issues }
internal data class FieldState(
    val farm: Farm? = null,
    val page: FieldPage = FieldPage.Inspections,
    val targets: List<FieldTarget> = emptyList(),
    val inspections: List<InspectionRecord> = emptyList(),
    val issues: List<IssueRecord> = emptyList(),
    val inspection: InspectionDetails? = null,
    val issue: IssueDetails? = null,
    val viewer: ByteArray? = null,
    val busy: Boolean = false,
    val error: AuthException? = null,
    val pendingInspection: InspectionDraft? = null,
    val inspectionSaved: Boolean = false,
    val pendingIssue: IssueDraft? = null,
    val queuedLocally: Boolean = false,
)

internal class FieldBrowser(private val scope: CoroutineScope, private val schedule: (String) -> Unit = {},
                            private val expired: () -> Unit) {
    private val mutable = kotlinx.coroutines.flow.MutableStateFlow(FieldState())
    val state = mutable.asStateFlow()
    private var repository: FieldRepository? = null
    private var job: Job? = null
    private var generation = 0L
    private data class PendingInspection(val draft: InspectionDraft, val saved: Boolean = false)
    private val pendingInspections = mutableMapOf<UUID, PendingInspection>()
    private val pendingIssues = mutableMapOf<UUID, IssueDraft>()

    fun open(repo: FieldRepository) {
        clear()
        repository = repo
    }

    fun clear() {
        generation++
        job?.cancel()
        repository = null
        pendingInspections.values.forEach { it.draft.photo?.file?.delete() }
        pendingInspections.clear()
        pendingIssues.clear()
        mutable.value = FieldState()
    }

    fun show(farm: Farm, page: FieldPage) {
        val current = mutable.value
        if (farm == current.farm && page == current.page) return
        val pending = pendingInspections[farm.id]
        load(FieldState(farm, page, pendingInspection = pending?.draft, inspectionSaved = pending?.saved == true,
            pendingIssue = pendingIssues[farm.id]))
    }

    fun reload() = load(mutable.value.copy(inspection = null, issue = null, viewer = null))

    private fun load(next: FieldState) = execute(next) { repo, farm ->
        val targets = repo.targets(farm)
        if (next.page == FieldPage.Inspections) {
            mutable.value = mutable.value.copy(targets = targets, inspections = repo.inspections(farm))
        } else {
            mutable.value = mutable.value.copy(targets = targets, issues = repo.issues(farm))
        }
    }

    fun openInspection(id: UUID) = execute(mutable.value.copy(inspection = null, viewer = null)) { repo, farm ->
        mutable.value = mutable.value.copy(inspection = repo.inspection(farm, id))
    }

    fun openIssue(id: UUID) = execute(mutable.value.copy(issue = null, viewer = null)) { repo, farm ->
        mutable.value = mutable.value.copy(issue = repo.issue(farm, id))
    }

    fun photo(record: PhotoRecord) = execute(mutable.value.copy(viewer = null)) { repo, farm ->
        mutable.value = mutable.value.copy(viewer = repo.photo(farm, record))
    }

    fun submit(draft: InspectionDraft) {
        val current = mutable.value
        val farm = current.farm ?: return
        if (current.busy || current.pendingInspection != null || draft.target !in current.targets) return
        pendingInspections[farm.id] = PendingInspection(draft)
        mutable.value = current.copy(pendingInspection = draft)
        retryInspection()
    }

    fun retryInspection() {
        val current = mutable.value
        val farm = current.farm ?: return
        val pending = pendingInspections[farm.id] ?: return
        if (current.busy) return
        val draft = pending.draft
        execute(current.copy(inspection = null, issue = null, viewer = null)) { repo, selected ->
            repo.local?.let { db ->
                val photo = draft.photo
                db.enqueue(PendingOperation(db.scope, selected.id.toString(), draft.id.toString(), draft.id.toString(),
                    "inspection", "create", null, draft.payload().apply { remove("id") }.toString(), System.currentTimeMillis(),
                    photo?.id?.toString(), photo?.mime, photo?.size, photo?.digest, photo?.captured?.toString()), photo)
                discardInspection()
                schedule(db.scope)
                mutable.value = mutable.value.copy(queuedLocally = true)
                return@execute
            }
            if (!pending.saved) {
                repo.createInspection(selected, draft)
                pendingInspections[selected.id] = pending.copy(saved = true)
                mutable.value = mutable.value.copy(inspectionSaved = true)
            }
            draft.photo?.let { repo.upload(selected, draft.id, it) }
            discardInspection()
            // Після квитанції збій читання не відновлює вже виконану команду.
            mutable.value = mutable.value.copy(inspection = repo.inspection(selected, draft.id))
        }
    }

    fun discardInspection() {
        val farm = mutable.value.farm ?: return
        pendingInspections.remove(farm.id)?.draft?.photo?.file?.delete()
        mutable.value = mutable.value.copy(pendingInspection = null, inspectionSaved = false, error = null)
    }

    fun submit(draft: IssueDraft) {
        val current = mutable.value
        val farm = current.farm ?: return
        if (current.busy || current.pendingIssue != null || draft.target !in current.targets) return
        pendingIssues[farm.id] = draft
        mutable.value = current.copy(pendingIssue = draft)
        retryIssue()
    }

    fun retryIssue() {
        val current = mutable.value
        val farm = current.farm ?: return
        val draft = pendingIssues[farm.id] ?: return
        if (current.busy) return
        execute(current.copy(inspection = null, issue = null, viewer = null)) { repo, selected ->
            repo.local?.let { db ->
                db.enqueue(PendingOperation(db.scope, selected.id.toString(), draft.id.toString(), draft.id.toString(),
                    "issue", "create", null, draft.payload().apply { remove("id") }.toString(), System.currentTimeMillis()), null)
                discardIssue()
                schedule(db.scope)
                mutable.value = mutable.value.copy(queuedLocally = true)
                return@execute
            }
            repo.createIssue(selected, draft)
            discardIssue()
            mutable.value = mutable.value.copy(issue = repo.issue(selected, draft.id))
        }
    }

    fun discardIssue() {
        val farm = mutable.value.farm ?: return
        pendingIssues.remove(farm.id)
        mutable.value = mutable.value.copy(pendingIssue = null, error = null)
    }

    fun changeStatus(issue: IssueRecord, next: IssueStatus, note: String?) {
        if (mutable.value.busy || mutable.value.issue?.record != issue) return
        execute(mutable.value) { repo, farm ->
            repo.local?.let { db ->
                val farmId = farm.id.toString()
                if (db.dao.queue(db.scope, farmId).any { it.resourceId == issue.id.toString() && it.state != "conflict" }) {
                    throw AuthException(AuthProblem.SERVER, 409)
                }
                val payload = JSONObject().put("status", next.wire)
                if (!note.isNullOrBlank()) payload.put("note", note.trim())
                db.enqueue(PendingOperation(db.scope, farmId, UUID.randomUUID().toString(), issue.id.toString(),
                    "issue", "update", issue.version, payload.toString(), System.currentTimeMillis()), null)
                schedule(db.scope)
                mutable.value = mutable.value.copy(queuedLocally = true)
                return@execute
            }
            repo.changeStatus(farm, issue, next, note)
            mutable.value = mutable.value.copy(issue = null)
            mutable.value = mutable.value.copy(issue = repo.issue(farm, issue.id))
        }
    }

    private fun execute(next: FieldState, action: suspend (FieldRepository, Farm) -> Unit) {
        val repo = repository ?: return
        val farm = next.farm ?: return
        val id = ++generation
        job?.cancel()
        mutable.value = next.copy(busy = true, error = null, queuedLocally = false)
        job = scope.launch {
            try {
                action(repo, farm)
            } catch (error: AuthException) {
                if (generation == id) {
                    when (error.problem) {
                        AuthProblem.UNAUTHORIZED -> expired()
                        AuthProblem.FORBIDDEN -> mutable.value = FieldState(farm = farm, page = next.page, busy = true,
                            pendingInspection = pendingInspections[farm.id]?.draft,
                            inspectionSaved = pendingInspections[farm.id]?.saved == true,
                            pendingIssue = pendingIssues[farm.id], error = error)
                        else -> mutable.value = mutable.value.copy(error = error)
                    }
                }
            } finally {
                if (generation == id) mutable.value = mutable.value.copy(busy = false)
            }
        }
    }
}

