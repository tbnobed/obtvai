import math
import os
from datetime import datetime
from enum import Enum
from typing import Optional, List, Any, Literal
from pydantic import BaseModel, Field, model_validator


class HealthStatus(BaseModel):
    status: str


class SpeechTranscriptionOut(BaseModel):
    text: str
    language: Optional[str] = None
    duration_seconds: float


# ── Media ─────────────────────────────────────────────────────────────────────

class MediaAssetOut(BaseModel):
    id: str
    filename: str
    original_path: Optional[str] = None
    source_path: Optional[str] = None
    curator_id: Optional[str] = None
    curator_asset_id: Optional[str] = None
    curator_folder_path: Optional[str] = None
    curator_requested_by: Optional[str] = None
    editorial_role: Optional[Literal["source", "episode", "unclassified"]] = None
    broadcast_status: Optional[Literal["not_applicable", "aired", "scheduled", "not_aired", "unknown"]] = None
    curator_original_air_date: Optional[datetime] = None
    curator_last_air_date: Optional[datetime] = None
    proxy_path: Optional[str] = None
    thumbnail_url: Optional[str] = None
    sprite_url: Optional[str] = None
    sprite_meta: Optional[dict] = None
    duration_seconds: Optional[float] = None
    width: Optional[int] = None
    height: Optional[int] = None
    fps: Optional[float] = None
    codec: Optional[str] = None
    file_size_bytes: Optional[int] = None
    folder_id: Optional[str] = None
    status: str
    processing_stage: Optional[str] = None
    processing_progress: Optional[float] = None
    scene_count: Optional[int] = None
    speaker_count: Optional[int] = None
    highlight_url: Optional[str] = None
    social_scores: Optional[List[Any]] = None
    social_analysis: Optional[dict] = None
    translated_languages: Optional[List[str]] = None
    dubbed_languages: Optional[List[str]] = None
    source_language_override: Optional[str] = None
    detected_language: Optional[str] = None
    language_detection: Optional[dict] = None
    synopsis: Optional[str] = None
    creative: Optional[Any] = None
    key_moments: Optional[List[Any]] = None
    qc_flags: Optional[dict] = None
    topics: Optional[List[str]] = None
    created_at: datetime
    updated_at: Optional[datetime] = None

    model_config = {"from_attributes": True}

    @model_validator(mode="after")
    def _derive_curator_id(self):
        # Curator-DIRECT ingests: the ingested file is the WebProxy itself
        # (<id>_video.mp4) and its parent folder name IS the Curator clip id.
        if self.curator_id is None and self.original_path:
            base = os.path.basename(self.original_path)
            if base.lower().endswith("_video.mp4"):
                parent = os.path.dirname(self.original_path)
                root = os.getenv("CURATOR_PROXY_ROOT", "/curator").rstrip("/")
                if parent.rstrip("/") == root:
                    # Flat layout (share mounted at the clip-folder level):
                    # the clip name is the filename prefix, not the parent dir.
                    self.curator_id = base[: -len("_video.mp4")]
                else:
                    self.curator_id = os.path.basename(parent)
        return self


class CuratorLinkInput(BaseModel):
    asset_id: str
    name: Optional[str] = None
    web_proxy_path: Optional[str] = None
    folder_path: Optional[str] = None
    requested_by: Optional[str] = None


class CuratorLinkResult(BaseModel):
    asset_id: str
    matched_media_ids: List[str] = []
    # True when the fuzzy fallback found multiple candidates and refused to
    # link (nothing written) — caller should retry later or flag for review.
    ambiguous: bool = False


class CuratorManifestAssetIn(BaseModel):
    asset_id: str = Field(min_length=1, max_length=200)
    name: Optional[str] = Field(default=None, max_length=1000)
    web_proxy_path: str = Field(min_length=1, max_length=4000)
    folder_path: Optional[str] = Field(default=None, max_length=4000)
    requested_by: Optional[str] = Field(default=None, max_length=500)


class CuratorManifestImportIn(BaseModel):
    manifest_name: Optional[str] = Field(default=None, max_length=1000)
    assets: List[CuratorManifestAssetIn] = Field(min_length=1, max_length=500)


class CuratorManifestImportItemOut(BaseModel):
    asset_id: str
    status: Literal["queued", "existing", "waiting", "failed"]
    media_id: Optional[str] = None
    job_id: Optional[str] = None
    retryable: bool = False
    error: Optional[str] = None


class CuratorManifestImportOut(BaseModel):
    items: List[CuratorManifestImportItemOut]


class TranslateRequest(BaseModel):
    target_language: str


class TranscriptSegmentUpdate(BaseModel):
    text: str
    lang: Optional[str] = None


class DubRequest(BaseModel):
    target_language: str
    use_cloned_voices: bool = False
    lip_sync: bool = False


class MediaListResponse(BaseModel):
    items: List[MediaAssetOut]
    total: int


class MediaFolderOut(BaseModel):
    id: str
    name: str
    parent_id: Optional[str] = None
    asset_count: int
    created_at: datetime

    model_config = {"from_attributes": True}


class MediaFolderInput(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    parent_id: Optional[str] = None


class MediaFolderUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    parent_id: Optional[str] = None


class CuratorFolderOut(BaseModel):
    path: str
    name: str
    parent: Optional[str] = None
    clip_count: int
    selected: bool


class CuratorFolderListOut(BaseModel):
    items: List[CuratorFolderOut]
    truncated: bool = False


class CuratorFolderSelectInput(BaseModel):
    path: str = Field(min_length=1, max_length=1024)
    selected: bool


class MediaMoveInput(BaseModel):
    media_ids: List[str] = Field(min_length=1)
    folder_id: Optional[str] = None


class MediaMoveResult(BaseModel):
    moved: int


class MediaIngestInput(BaseModel):
    file_path: str
    title: Optional[str] = None


class MediaLinkImportInput(BaseModel):
    url: str
    title: Optional[str] = None


class LibraryStats(BaseModel):
    total_assets: int
    total_duration_seconds: float
    speech_indexed_seconds: float
    status_counts: dict[str, int]
    storage_bytes: int
    recent_activity: List[MediaAssetOut]


# ── Scenes / Transcript / Faces ───────────────────────────────────────────────

class SceneOut(BaseModel):
    id: str
    media_id: str
    start_time: float
    end_time: float
    thumbnail_url: Optional[str] = None
    description: Optional[str] = None
    embedding_id: Optional[str] = None

    model_config = {"from_attributes": True}


class TranscriptSegmentOut(BaseModel):
    id: str
    media_id: str
    start_time: float
    end_time: float
    text: str
    speaker: Optional[str] = None
    confidence: Optional[float] = None
    sentiment: Optional[float] = None
    emotion: Optional[str] = None

    model_config = {"from_attributes": True}


class FaceAppearance(BaseModel):
    start_time: float
    end_time: float


class FaceClusterOut(BaseModel):
    cluster_id: str
    media_id: str
    label: Optional[str] = None
    thumbnail_url: Optional[str] = None
    appearances: List[FaceAppearance] = []

    model_config = {"from_attributes": True}


# ── Search ────────────────────────────────────────────────────────────────────

class SearchQuery(BaseModel):
    editorial_role: Optional[Literal["source", "episode", "unclassified"]] = None
    query: str
    workspace_id: Optional[str] = None
    collection_id: Optional[str] = None
    media_id: Optional[str] = None
    media_ids: Optional[List[str]] = None
    search_type: Literal["combined", "transcript", "visual", "filename", "person"] = "combined"
    limit: int = 20
    media_type: Optional[Literal["all", "hide_images", "images"]] = None
    status: Optional[str] = None
    folder: Optional[str] = None
    person: Optional[str] = None
    topic: Optional[str] = None


class SearchResultOut(BaseModel):
    media_id: str
    filename: str
    thumbnail_url: Optional[str] = None
    start_time: float
    end_time: float
    score: float
    match_type: str
    snippet: Optional[str] = None


class SearchResponse(BaseModel):
    results: List[SearchResultOut]
    query: str
    took_ms: float


class SimilarMomentQuery(BaseModel):
    media_id: str
    time: float
    limit: int = 10


class SavedSearchCreate(BaseModel):
    name: str
    query: str
    search_type: str = "combined"


class SavedSearchOut(BaseModel):
    id: str
    name: str
    query: str
    search_type: str
    created_at: datetime


class CoMomentOut(BaseModel):
    media_id: str
    filename: str
    thumbnail_url: Optional[str] = None
    start_time: float
    end_time: float
    duration_seconds: float
    kind: str  # "on_camera" (both faces on screen) or "conversation" (both speaking nearby)


class CoMomentsOut(BaseModel):
    person_a_id: str
    person_b_id: str
    person_a_name: str
    person_b_name: str
    shared_assets: int
    moments: List[CoMomentOut] = []


class SearchHistoryItemOut(BaseModel):
    id: str
    query: str
    result_count: int
    searched_at: datetime

    model_config = {"from_attributes": True}


class ScriptMatchRequest(BaseModel):
    script: str
    media_id: Optional[str] = None
    media_ids: Optional[List[str]] = None
    matches_per_line: int = 3


class ScriptMatchLineOut(BaseModel):
    line: str
    matches: List[SearchResultOut] = []


class ScriptMatchResponse(BaseModel):
    lines: List[ScriptMatchLineOut]
    took_ms: float


# ── Renders & publishing ──────────────────────────────────────────────────────

class RenderPresetInput(BaseModel):
    preset: str = "original"
    burn_captions: bool = False


class RenderRequestIn(BaseModel):
    media_id: str
    start_time: float
    end_time: float
    label: Optional[str] = None
    clip_list_id: Optional[str] = None
    project_id: Optional[str] = None
    preset: str = "original"
    burn_captions: bool = False


class RenderJobOut(BaseModel):
    id: str
    media_id: str
    filename: Optional[str] = None
    clip_list_id: Optional[str] = None
    project_id: Optional[str] = None
    label: Optional[str] = None
    start_time: float
    end_time: float
    preset: str
    burn_captions: bool
    options: Optional[dict] = None
    unreviewed: Optional[bool] = None
    status: str
    progress: float
    output_url: Optional[str] = None
    error_message: Optional[str] = None
    publish_status: Optional[str] = None
    publish_url: Optional[str] = None
    publish_error: Optional[str] = None
    publish_stats: Optional[dict] = None
    created_at: datetime
    finished_at: Optional[datetime] = None


class PublishRequestIn(BaseModel):
    platform: str = "youtube"
    title: str
    description: Optional[str] = None
    tags: List[str] = []
    privacy: str = "unlisted"


class PublishPlatformsOut(BaseModel):
    youtube: bool


# ── Reels ─────────────────────────────────────────────────────────────────────

class ReelRequestIn(BaseModel):
    prompt: str = Field(min_length=3, max_length=500)
    media_id: Optional[str] = None
    media_ids: Optional[List[str]] = None
    project_id: Optional[str] = None
    target_duration_seconds: Optional[float] = Field(default=None, ge=30, le=14400)
    preset: Literal["original", "vertical"] = "original"
    burn_captions: bool = False
    max_clips: int = Field(default=6, ge=1, le=500)
    pace: Literal["fast", "normal", "cinematic"] = "normal"
    # Select clips and return a draft without rendering — render later via
    # POST /reels/{id}/render (optionally with a user-curated clip list).
    dry_run: bool = False


class ReelFeedbackIn(BaseModel):
    rating: Optional[Literal["up", "down"]] = None


class ReelClipOut(BaseModel):
    media_id: str
    filename: str
    start_time: float
    end_time: float
    snippet: Optional[str] = None
    thumbnail_url: Optional[str] = None


class ReelJobOut(BaseModel):
    id: str
    prompt: str
    media_id: Optional[str] = None
    project_id: Optional[str] = None
    target_duration_seconds: Optional[float] = None
    pace: Optional[str] = None
    rating: Optional[str] = None
    cut_version: Optional[int] = None
    preset: str
    burn_captions: bool
    unreviewed: Optional[bool] = None
    clips: List[ReelClipOut] = []
    status: str
    progress: float
    output_url: Optional[str] = None
    error_message: Optional[str] = None
    created_at: datetime
    finished_at: Optional[datetime] = None


class SocialCutItemIn(BaseModel):
    clip_id: Optional[str] = None
    platform: Optional[Literal["youtube", "instagram", "x", "facebook", "tiktok"]] = None
    title: Optional[str] = Field(default=None, max_length=160)
    start_time: float = Field(ge=0)
    end_time: float = Field(gt=0)
    aspect: Literal["9:16", "4:5", "1:1", "16:9"] = "9:16"
    framing: Literal["follow_speaker", "fit_blur", "center_crop"] = "follow_speaker"
    burn_captions: bool = True
    caption_style: Literal["bold_outline", "boxed", "clean"] = "bold_outline"
    caption_position: Literal["lower", "middle", "upper"] = "lower"


class SocialCutsRequestIn(BaseModel):
    platform: Optional[Literal["youtube", "instagram", "x", "facebook", "tiktok"]] = None
    clip_ids: Optional[List[str]] = None
    items: Optional[List[SocialCutItemIn]] = None


# ── Jobs ──────────────────────────────────────────────────────────────────────

class ProcessingJobOut(BaseModel):
    id: str
    media_id: Optional[str] = None
    filename: Optional[str] = None
    job_type: str
    status: str
    progress: Optional[float] = None
    error_message: Optional[str] = None
    logs: List[str] = []
    retry_count: int = 0
    created_at: datetime
    started_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None

    model_config = {"from_attributes": True}


class MediaReportInput(BaseModel):
    media_ids: List[str] = Field(min_length=1, max_length=100)


class MediaReportStatusOut(BaseModel):
    id: str
    status: str
    progress: float = 0.0
    total_assets: int
    processed_assets: int = 0
    failed_assets: int = 0
    logs: List[str] = []
    error_message: Optional[str] = None
    download_url: Optional[str] = None
    publish_status: Optional[str] = None
    publish_error: Optional[str] = None
    published_report_id: Optional[str] = None
    published_name: Optional[str] = None
    published_clip_count: Optional[int] = None
    published_at: Optional[datetime] = None
    created_at: datetime
    started_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None


# ── AI ────────────────────────────────────────────────────────────────────────

class AIQuestion(BaseModel):
    question: str
    conversation_id: Optional[str] = None
    media_id: Optional[str] = None
    workspace_id: Optional[str] = None
    collection_id: Optional[str] = None


class AICitationOut(BaseModel):
    media_id: str
    filename: str
    start_time: float
    end_time: float
    snippet: Optional[str] = None
    thumbnail_url: Optional[str] = None


class AIAnswerOut(BaseModel):
    answer: str
    conversation_id: str
    citations: Optional[List[AICitationOut]] = None
    # Set when the assistant CREATED a project from this turn.
    project_id: Optional[str] = None
    project_name: Optional[str] = None


class ConversationOut(BaseModel):
    id: str
    title: Optional[str] = None
    created_at: datetime
    message_count: int = 0
    archive_scope: Optional[dict] = None

    model_config = {"from_attributes": True}


class AIMessageOut(BaseModel):
    id: str
    conversation_id: str
    role: str
    content: str
    citations: Optional[List[AICitationOut]] = None
    project_id: Optional[str] = None
    project_name: Optional[str] = None
    created_at: datetime

    model_config = {"from_attributes": True}


# ── Clips ──────────────────────────────────────────────────────────────────────

class ClipOut(BaseModel):
    id: str
    media_id: str
    filename: Optional[str] = None
    start_time: float
    end_time: float
    label: Optional[str] = None
    notes: Optional[str] = None
    approved: bool = False
    match_reason: Optional[str] = None
    thumbnail_url: Optional[str] = None

    model_config = {"from_attributes": True}


class MarkerOut(BaseModel):
    id: str
    media_id: str
    time: float
    end_time: Optional[float] = None
    kind: str
    note: Optional[str] = None
    source: str
    created_at: datetime

    model_config = {"from_attributes": True}


class MarkerInput(BaseModel):
    time: float
    end_time: Optional[float] = None
    kind: str = "marker"
    note: Optional[str] = None


class ClipListOut(BaseModel):
    id: str
    name: str
    description: Optional[str] = None
    project_id: Optional[str] = None
    locked: bool = False
    created_at: datetime
    clips: List[ClipOut] = []

    model_config = {"from_attributes": True}


class ClipInput(BaseModel):
    media_id: str
    start_time: float
    end_time: float
    label: Optional[str] = None
    notes: Optional[str] = None
    approved: bool = False
    match_reason: Optional[str] = None


class ClipListInput(BaseModel):
    name: str
    description: Optional[str] = None
    project_id: Optional[str] = None
    clips: List[ClipInput] = []


class ClipListUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    project_id: Optional[str] = None
    locked: Optional[bool] = None
    clips: Optional[List[ClipInput]] = None


class ClipExportInput(BaseModel):
    format: str


class ClipExportResult(BaseModel):
    format: str
    content: str
    filename: str


class TightenInput(BaseModel):
    silence_threshold: float = 1.25
    remove_fillers: bool = True


class TightenCut(BaseModel):
    start: float
    end: float
    reason: str  # silence | filler


class TightenResult(BaseModel):
    media_id: str
    clip_list_id: str
    kept_segments: int
    cuts: List[TightenCut] = []
    removed_seconds: float
    original_duration: float


class RoughCutInput(BaseModel):
    preset: str = "original"
    burn_captions: bool = False


class StoryRequestIn(BaseModel):
    asset_ids: List[str]
    prompt: Optional[str] = None
    project_id: Optional[str] = None
    target_duration_seconds: Optional[float] = Field(default=None, ge=30, le=14400)


class StoryJobOut(BaseModel):
    id: str
    prompt: Optional[str] = None
    project_id: Optional[str] = None
    asset_ids: List[str] = []
    status: str
    progress: float
    title: Optional[str] = None
    narrative: Optional[str] = None
    script: Optional[str] = None
    clip_list_id: Optional[str] = None
    target_duration_seconds: Optional[float] = None
    error_message: Optional[str] = None
    created_at: datetime
    finished_at: Optional[datetime] = None


# ── People ────────────────────────────────────────────────────────────────────

class PersonOut(BaseModel):
    id: str
    display_name: str
    name_source: Optional[str] = None
    thumbnail_url: Optional[str] = None
    speech_style: Optional[str] = None
    key_topics: List[str] = []
    summary: Optional[str] = None
    asset_count: int = 0
    total_speaking_seconds: float = 0
    segment_count: int = 0
    updated_at: Optional[datetime] = None
    voice_preset: Optional[str] = None
    voice_settings: Optional[dict] = None
    face_search: Optional[dict] = None
    status: str = "active"
    held_reason: Optional[str] = None
    anchor: bool = False
    confirmed_sample_count: int = 0
    name_hint: Optional[str] = None
    name_hint_source: Optional[str] = None
    review_required: bool = False
    on_screen_seconds: Optional[float] = None
    quality_score: Optional[float] = None
    low_evidence: bool = False
    review_prompted: bool = False


class PersonAppearanceOut(BaseModel):
    media_id: str
    filename: str
    thumbnail_url: Optional[str] = None
    duration_seconds: Optional[float] = None
    speaker_label: Optional[str] = None
    face_cluster_id: Optional[str] = None
    speaking_seconds: Optional[float] = None
    segment_count: Optional[int] = None
    first_spoken_at: Optional[float] = None
    merged_from: Optional[dict] = None
    # Lip-sync detection ran and this voice matched no on-screen face
    # (narration / voiceover).
    off_camera: bool = False
    # This clip is a confirmed sample of the person (anchor evidence).
    confirmed: bool = False


class PersonDetailOut(PersonOut):
    appearances: List[PersonAppearanceOut] = []


class SpeakingMomentOut(BaseModel):
    start_time: float
    end_time: float
    text: str


class OnCameraRangeOut(BaseModel):
    start_time: float
    end_time: float


class PersonAssetMomentsOut(BaseModel):
    media_id: str
    speaking: List[SpeakingMomentOut] = []
    on_camera: List[OnCameraRangeOut] = []


class AssetPersonOut(BaseModel):
    person_id: str
    display_name: str
    thumbnail_url: Optional[str] = None
    speaker_label: Optional[str] = None
    speaking_seconds: Optional[float] = None
    speaking: List[SpeakingMomentOut] = []
    on_camera: List[OnCameraRangeOut] = []


class PersonUpdateIn(BaseModel):
    display_name: str | None = None
    summary: str | None = None


class ReprofileIn(BaseModel):
    use_web: bool = False


class PersonMergeIn(BaseModel):
    source_person_id: str


class PersonSplitIn(BaseModel):
    media_id: str
    speaker_label: str | None = None
    face_cluster_id: str | None = None


class PersonUnmergeIn(BaseModel):
    merged_from_person_id: str


class PersonSampleRef(BaseModel):
    media_id: str
    speaker_label: Optional[str] = None
    face_cluster_id: Optional[str] = None


class PersonConfirmIn(BaseModel):
    # Confirm every current clip of this person, or only the listed ones.
    all_current: bool = False
    samples: List[PersonSampleRef] = []
    # Faces the reviewer deselected in the review grid: the face is taken off
    # this person (a voice on the same clip stays).
    remove: List[PersonSampleRef] = []


class ReviewGridItemOut(BaseModel):
    appearance_id: str
    media_id: str
    media_filename: Optional[str] = None
    speaker_label: Optional[str] = None
    face_cluster_id: str
    thumbnail_url: Optional[str] = None
    speaking_seconds: Optional[float] = None
    confirmed: bool = False
    # 1 - cosine similarity to the centre of this person's faces; outliers first.
    distance: Optional[float] = None


class ReviewGridOut(BaseModel):
    person_id: str
    items: List[ReviewGridItemOut]
    voice_only_count: int = 0


class PeopleBulkIn(BaseModel):
    action: Literal["archive", "reject", "restore", "release", "merge", "unname"]
    person_ids: List[str] = Field(min_length=1, max_length=500)
    target_person_id: Optional[str] = None
    # unname: people named or confirmed by hand are skipped unless the
    # editor accepted the warning.
    confirm_protected: bool = False


class PeopleBulkOut(BaseModel):
    action: str
    changed: int
    skipped: List[str] = []
    batch_id: Optional[str] = None


class NameRemovalUndoOut(BaseModel):
    restored: int
    skipped: int
    rejections_lifted: List[str] = []


class PersonBriefOut(BaseModel):
    id: str
    display_name: str
    name_source: Optional[str] = None
    thumbnail_url: Optional[str] = None
    asset_count: int = 0
    total_speaking_seconds: float = 0
    status: str = "active"
    anchor: bool = False


class SamePersonPairOut(BaseModel):
    a: PersonBriefOut
    b: PersonBriefOut
    confidence: float
    confidence_label: str
    reason: str
    face_similarity: Optional[float] = None
    voice_similarity: Optional[float] = None


class SamePersonQueueOut(BaseModel):
    items: List[SamePersonPairOut]
    report_id: Optional[str] = None
    report_created_at: Optional[datetime] = None


class SamePersonDecisionIn(BaseModel):
    person_a: str
    person_b: str
    same: bool
    # When same=True: which of the two keeps the identity (defaults to a).
    keep: Optional[str] = None


class MaintenanceReportSummaryOut(BaseModel):
    id: str
    kind: str
    status: str
    created_at: datetime
    created_by: Optional[str] = None
    applied_at: Optional[datetime] = None
    applied_by: Optional[str] = None
    counts: dict = {}


class MaintenanceReportOut(MaintenanceReportSummaryOut):
    params: Optional[dict] = None
    report: Optional[dict] = None
    result: Optional[dict] = None


class MaintenanceReportListOut(BaseModel):
    items: List[MaintenanceReportSummaryOut]


class MaintenanceApplyIn(BaseModel):
    # Must repeat the report id: an explicit confirmation of the reviewed report.
    confirm_report_id: str
    # Optional subset of proposal / candidate ids; default = everything listed.
    item_ids: Optional[List[str]] = None


class MaintenanceUndoIn(BaseModel):
    # Low-evidence people: which applied section to undo.
    section: Literal["faces", "voice"]


class IdentifyRunIn(BaseModel):
    scope: str  # assets | person | library
    media_ids: Optional[List[str]] = None
    person_id: Optional[str] = None
    second_pass: bool = False  # identify leftovers (detached faces, lip-synced voices with no person)


class IdentifyRunOut(BaseModel):
    id: str
    scope_kind: str
    scope: dict = {}
    status: str
    total: int
    created_by: Optional[str] = None
    created_at: datetime
    paused_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None
    counts: dict = {}
    report: Optional[dict] = None


class IdentifyRunListOut(BaseModel):
    items: List[IdentifyRunOut]


class ReanalyzePreviewOut(BaseModel):
    people_to_delete: int
    assets: int


class VoiceSampleOut(BaseModel):
    id: str
    person_id: str
    source: str
    status: str
    media_id: Optional[str] = None
    filename: Optional[str] = None
    start_time: Optional[float] = None
    end_time: Optional[float] = None
    duration_seconds: Optional[float] = None
    error_message: Optional[str] = None
    created_at: datetime


class VoiceProfileOut(BaseModel):
    person_id: str
    ready: bool
    total_sample_seconds: float
    min_sample_seconds: float
    samples: List[VoiceSampleOut] = []
    has_lipsync_reference: bool = False


class VoiceSampleFromSegmentIn(BaseModel):
    media_id: str
    start_time: float
    end_time: float


class VoiceSettingsIn(BaseModel):
    speed: Optional[float] = None
    temperature: Optional[float] = None
    top_p: Optional[float] = None
    repetition_penalty: Optional[float] = None
    # Synthesis engine: turbo (Chatterbox-Turbo, English), chatterbox
    # (multilingual), qwen3 (Qwen3-TTS), xtts. Empty = automatic.
    engine: Optional[str] = None


class VoiceSpeakIn(BaseModel):
    text: str
    language: str = "en"
    settings: Optional[VoiceSettingsIn] = None
    speed: Optional[float] = None
    target_seconds: Optional[float] = None


class VoiceTuneIn(BaseModel):
    text: str
    language: str = "en"


class VoicePresetIn(BaseModel):
    preset: str


class VoiceGenerationOut(BaseModel):
    id: str
    person_id: str
    text: str
    language: str
    status: str
    progress: float
    duration_seconds: Optional[float] = None
    error_message: Optional[str] = None
    created_at: datetime
    preset: Optional[str] = None
    settings: Optional[dict] = None
    video_status: Optional[str] = None
    video_error: Optional[str] = None


class RunStageIn(BaseModel):
    job_type: str


class ResumeStalledOut(BaseModel):
    assets_resumed: int
    jobs_created: int
    assets_marked_ready: int


class EmotionFacetOut(BaseModel):
    emotion: str
    count: int


class EmotionMomentOut(BaseModel):
    media_id: str
    filename: str
    thumbnail_url: Optional[str] = None
    start_time: float
    end_time: float
    text: str
    speaker: Optional[str] = None
    sentiment: Optional[float] = None
    emotion: str


class EmotionMomentsOut(BaseModel):
    items: List[EmotionMomentOut]


class SentimentAssetOut(BaseModel):
    media_id: str
    filename: str
    thumbnail_url: Optional[str] = None
    avg_sentiment: float
    scored_segments: int
    dominant_emotion: Optional[str] = None


class SentimentOverviewOut(BaseModel):
    scored_segments: int
    total_segments: int
    scored_assets: int
    avg_sentiment: Optional[float] = None
    positive_count: int
    neutral_count: int
    negative_count: int
    emotions: List[EmotionFacetOut]
    top_positive: List[SentimentAssetOut]
    top_negative: List[SentimentAssetOut]


class ReanalyzeOut(BaseModel):
    assets_queued: int
    jobs_created: int


class PeoplePageOut(BaseModel):
    items: list["PersonOut"]
    total: int


class PersonMatchOut(BaseModel):
    person_id: str
    display_name: str
    thumbnail_url: Optional[str] = None
    asset_count: int
    similarity: float
    strong: bool


class PersonEnrollOut(BaseModel):
    person: "PersonOut"
    matches: List[PersonMatchOut] = []


class CoAppearanceNodeOut(BaseModel):
    person_id: str
    display_name: str
    thumbnail_url: Optional[str] = None
    asset_count: int


class CoAppearancePairOut(BaseModel):
    person_a_id: str
    person_b_id: str
    shared_assets: int
    together_seconds: float


class CoAppearanceGraphOut(BaseModel):
    nodes: List[CoAppearanceNodeOut] = []
    pairs: List[CoAppearancePairOut] = []


# ── Insights ──────────────────────────────────────────────────────────────────

class InsightPersonRefOut(BaseModel):
    person_id: Optional[str] = None
    display_name: str


class InsightTopicRefOut(BaseModel):
    key: str
    label: str


class InsightItemOut(BaseModel):
    title: str
    detail: str
    related_people: Optional[List[InsightPersonRefOut]] = None
    related_topics: Optional[List[InsightTopicRefOut]] = None


class StoryOpportunityOut(BaseModel):
    title: str
    rationale: str
    asset_ids: List[str]
    people: List[InsightPersonRefOut] = []
    total_duration_seconds: float


class CoverageGapOut(BaseModel):
    key: str
    label: str
    asset_count: int


class TopPersonOut(BaseModel):
    person_id: str
    display_name: str
    thumbnail_url: Optional[str] = None
    asset_count: int
    speaking_seconds: float


class TopTopicOut(BaseModel):
    key: str
    topic: str
    asset_count: int


class KeywordHeatmapRowOut(BaseModel):
    key: str
    label: str
    total: int
    counts: List[int]


class KeywordHeatmapOut(BaseModel):
    months: List[str]
    rows: List[KeywordHeatmapRowOut]


class LibraryInsightsStatsOut(BaseModel):
    total_assets: int
    total_duration_seconds: float
    speech_indexed_seconds: float
    total_people: int
    named_people_count: int
    unidentified_people_count: int
    transcribed_assets: int
    total_speaking_seconds: float


class LibraryInsightsOut(BaseModel):
    generated_at: Optional[datetime] = None
    headline: Optional[str] = None
    insights: List[InsightItemOut] = []
    opportunities: List[StoryOpportunityOut] = []
    coverage_gaps: List[CoverageGapOut] = []
    stats: LibraryInsightsStatsOut
    top_people: List[TopPersonOut] = []
    top_topics: List[TopTopicOut] = []


# ── Trends ────────────────────────────────────────────────────────────────────

class TrendHeadlineOut(BaseModel):
    title: str
    url: Optional[str] = None


class TrendMatchedTopicOut(BaseModel):
    key: str
    topic: str
    asset_count: int


class YoutubeTrendOut(BaseModel):
    rank: int
    title: str
    channel: Optional[str] = None
    url: Optional[str] = None
    views: Optional[int] = None
    matched_topics: List[TrendMatchedTopicOut] = []


class WebTrendOut(BaseModel):
    rank: int
    key: str
    topic: str
    asset_count: int
    result_count: int
    headlines: List[TrendHeadlineOut] = []


class TrendsOut(BaseModel):
    fetched_at: Optional[datetime] = None
    youtube_configured: bool
    web_configured: bool
    youtube: List[YoutubeTrendOut] = []
    web: List[WebTrendOut] = []


# ── Instagram trend monitoring ───────────────────────────────────────────────

class IgTrendMatchOut(BaseModel):
    media_id: str
    title: Optional[str] = None
    score: float
    start_time: float
    end_time: float
    text: str
    air_date: Optional[str] = None
    broadcast_status: str = "unknown"
    thumbnail_url: Optional[str] = None


class IgTrendAccountOut(BaseModel):
    id: str
    username: str
    name: Optional[str] = None
    biography: Optional[str] = None
    profile_picture_url: Optional[str] = None
    followers: Optional[int] = None
    media_count: Optional[int] = None
    status: Literal["candidate", "tracked", "rejected", "unavailable", "excluded"]
    origin: str
    discovered_via: Optional[str] = None
    relevance: Optional[float] = None
    relevance_reason: Optional[str] = None
    first_seen_at: datetime
    last_checked_at: Optional[datetime] = None
    last_error: Optional[str] = None


class IgTrendOpportunityOut(BaseModel):
    id: str
    status: Literal["new", "saved", "dismissed", "sent"]
    momentum_state: Literal["measuring", "rising", "steady", "cooling", "older"]
    momentum: Optional[float] = None
    velocity_per_hour: Optional[float] = None
    baseline_per_hour: Optional[float] = None
    accelerating: Optional[bool] = None
    snapshot_count: int = 0
    post_id: str
    permalink: Optional[str] = None
    caption: Optional[str] = None
    transcript: Optional[str] = None
    transcript_status: Optional[str] = None
    media_product_type: Optional[str] = None
    thumbnail_url: Optional[str] = None
    posted_at: Optional[datetime] = None
    likes: Optional[int] = None
    comments: Optional[int] = None
    views: Optional[int] = None
    relevance: Optional[float] = None
    relevance_reason: Optional[str] = None
    theme: Optional[str] = None
    account_username: str
    account_name: Optional[str] = None
    account_followers: Optional[int] = None
    account_picture_url: Optional[str] = None
    matches: List[IgTrendMatchOut] = []
    matched_at: Optional[datetime] = None
    project_id: Optional[str] = None
    updated_at: Optional[datetime] = None


class IgTrendPostOut(BaseModel):
    """A tracked account's post that has no episode matches (not an opportunity)."""
    post_id: str
    unmatched_reason: Literal["pending", "no_caption", "off_topic"]
    snapshot_count: int = 0
    permalink: Optional[str] = None
    caption: Optional[str] = None
    transcript: Optional[str] = None
    transcript_status: Optional[str] = None
    media_product_type: Optional[str] = None
    thumbnail_url: Optional[str] = None
    posted_at: Optional[datetime] = None
    likes: Optional[int] = None
    comments: Optional[int] = None
    views: Optional[int] = None
    relevance: Optional[float] = None
    relevance_reason: Optional[str] = None
    theme: Optional[str] = None
    account_username: str
    account_name: Optional[str] = None
    account_followers: Optional[int] = None
    account_picture_url: Optional[str] = None


class IgTrendRunOut(BaseModel):
    id: str
    status: str
    progress: Optional[float] = None
    error_message: Optional[str] = None
    started_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None
    created_at: Optional[datetime] = None
    logs: List[str] = []


class IgTrendAccountCounts(BaseModel):
    candidate: int = 0
    tracked: int = 0
    rejected: int = 0
    unavailable: int = 0
    excluded: int = 0


class IgTrendsOut(BaseModel):
    instagram_configured: bool
    discovery_configured: bool
    llm_configured: bool
    min_views: int
    accounts: IgTrendAccountCounts
    last_run: Optional[IgTrendRunOut] = None
    opportunities: List[IgTrendOpportunityOut] = []
    other_posts: List[IgTrendPostOut] = []


class IgTrendAccountIn(BaseModel):
    username: str = Field(min_length=1, max_length=64)


class IgTrendAccountUpdate(BaseModel):
    status: Literal["tracked", "excluded", "candidate"]


class IgTrendOpportunityUpdate(BaseModel):
    status: Literal["new", "saved", "dismissed"]


class IgTrendStudioIn(BaseModel):
    media_ids: Optional[List[str]] = None


class IgTrendStudioOut(BaseModel):
    project_id: str
    opportunity: IgTrendOpportunityOut


# ── Socials ──────────────────────────────────────────────────────────────────

class SocialProgramIn(BaseModel):
    name: str = Field(min_length=1)


class SocialProgramOut(BaseModel):
    id: str
    name: str
    created_at: datetime


class SocialChannelIn(BaseModel):
    program_id: str
    platform: Literal["youtube", "instagram", "facebook", "tiktok"]
    handle: str = Field(min_length=1)
    url: Optional[str] = None


class SocialChannelUpdateIn(BaseModel):
    handle: Optional[str] = Field(default=None, min_length=1)
    url: Optional[str] = None


class SocialChannelOut(BaseModel):
    id: str
    program_id: str
    platform: str
    handle: str
    url: Optional[str] = None
    external_id: Optional[str] = None
    display_name: Optional[str] = None
    avatar_url: Optional[str] = None
    last_sync_at: Optional[datetime] = None
    last_error: Optional[str] = None
    created_at: datetime


class SocialSnapshotOut(BaseModel):
    fetched_at: datetime
    followers: Optional[int] = None
    total_views: Optional[int] = None
    posts_count: Optional[int] = None


class SocialPostOut(BaseModel):
    id: str
    channel_id: str
    platform: str
    external_id: str
    title: Optional[str] = None
    url: Optional[str] = None
    thumbnail_url: Optional[str] = None
    published_at: Optional[datetime] = None
    views: Optional[int] = None
    likes: Optional[int] = None
    comments: Optional[int] = None
    shares: Optional[int] = None
    fetched_at: datetime


class SocialTopPostOut(BaseModel):
    title: Optional[str] = None
    url: Optional[str] = None
    thumbnail_url: Optional[str] = None
    views: Optional[int] = None
    likes: Optional[int] = None
    published_at: Optional[datetime] = None


class SocialChannelStatsOut(BaseModel):
    """Read-time stats over posts published in the last 30 days (current counts)."""
    posts_30d: int = 0
    posts_per_week: Optional[float] = None
    views_30d: Optional[int] = None
    likes_30d: Optional[int] = None
    comments_30d: Optional[int] = None
    avg_views_per_post: Optional[float] = None
    avg_likes_per_post: Optional[float] = None
    avg_comments_per_post: Optional[float] = None
    engagement_rate: Optional[float] = None  # (likes+comments)/views, posts with views only
    followers_change_7d: Optional[int] = None
    followers_change_30d: Optional[int] = None
    last_post_at: Optional[datetime] = None
    top_post: Optional[SocialTopPostOut] = None


class SocialChannelOverviewOut(SocialChannelOut):
    latest: Optional[SocialSnapshotOut] = None
    week_ago: Optional[SocialSnapshotOut] = None
    latest_post_thumbnail: Optional[str] = None
    stats: SocialChannelStatsOut = SocialChannelStatsOut()


class SocialProgramOverviewOut(BaseModel):
    id: str
    name: str
    created_at: datetime
    channels: List[SocialChannelOverviewOut] = []


class SocialsOverviewOut(BaseModel):
    programs: List[SocialProgramOverviewOut] = []
    last_synced_at: Optional[datetime] = None
    youtube_configured: bool
    meta_configured: bool
    tiktok_configured: bool


class SocialAiSectionOut(BaseModel):
    title: Optional[str] = None
    body: Optional[str] = None
    bullets: List[str] = []


class SocialTopVideoOut(BaseModel):
    id: Optional[str] = None
    title: str
    views: Optional[int] = None
    likes: Optional[int] = None
    comments: Optional[int] = None
    published_at: Optional[str] = None
    thumbnail_url: Optional[str] = None


class SocialChannelAnalysisOut(BaseModel):
    channel_id: str
    status: Literal["running", "ready", "error"] = "running"
    error: Optional[str] = None
    analyzed_at: datetime
    analysis_version: Optional[int] = None
    analysis_metrics: Optional[dict] = None
    data_warnings: List[str] = []
    subs3: Optional[int] = None
    subs6: Optional[int] = None
    subs12: Optional[int] = None
    ai_summary: Optional[str] = None
    ai_recommendations: List[str] = []
    # v1 compatibility fields.  New reports leave these null/empty; clients
    # should use analysis_metrics and ai_* instead.
    est_monthly_revenue: float = 0
    margin_percent: float = 0
    risk_level: str = "unknown"
    top_videos: List[SocialTopVideoOut] = []
    ai_sections: List[SocialAiSectionOut] = []
    avg_views: Optional[float] = None
    avg_likes: Optional[float] = None
    avg_comments: Optional[float] = None
    engagement_rate: Optional[float] = None


class SocialsInsightsOut(BaseModel):
    status: Literal["running", "ready"] = "ready"
    generated_at: datetime
    working: List[str] = []
    not_working: List[str] = []
    recommendations: List[str] = []
    model_used: bool


# ── Projects ──────────────────────────────────────────────────────────────────

class ProjectCounts(BaseModel):
    clip_lists: int = 0
    stories: int = 0
    reels: int = 0
    renders: int = 0


class ProjectOut(BaseModel):
    id: str
    name: str
    description: Optional[str] = None
    script: Optional[str] = None
    status: str = "active"
    media_ids: List[str] = []
    media_ranges: Optional[dict] = None
    target_runtime_seconds: Optional[float] = None
    created_at: datetime
    updated_at: Optional[datetime] = None
    counts: ProjectCounts


class ProjectInput(BaseModel):
    name: str = Field(min_length=1)
    description: Optional[str] = None
    script: Optional[str] = None
    media_ids: Optional[List[str]] = None
    media_ranges: Optional[dict] = None
    target_runtime_seconds: Optional[float] = None


class ProjectUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1)
    description: Optional[str] = None
    script: Optional[str] = None
    status: Optional[Literal["active", "archived"]] = None
    media_ids: Optional[List[str]] = None
    media_ranges: Optional[dict] = None
    target_runtime_seconds: Optional[float] = None


# ── Campaign Builder ──────────────────────────────────────────────────────────

class CampaignStatus(str, Enum):
    draft = "draft"
    active = "active"
    completed = "completed"
    archived = "archived"


class CampaignDeliverableKind(str, Enum):
    promo = "promo"
    reel = "reel"
    thumbnail = "thumbnail"
    social_copy = "social_copy"


class DeliverableStatus(str, Enum):
    pending = "pending"
    queued = "queued"
    running = "running"
    dispatch_unknown = "dispatch_unknown"
    draft_ready = "draft_ready"
    ready = "ready"
    failed = "failed"


class CampaignClip(BaseModel):
    media_id: str = Field(min_length=1)
    start_time: float = Field(ge=0)
    end_time: float = Field(gt=0)
    filename: Optional[str] = None
    snippet: Optional[str] = None

    @model_validator(mode="after")
    def validate_timecode(self):
        if not math.isfinite(self.start_time) or not math.isfinite(self.end_time):
            raise ValueError("Clip timecodes must be finite numbers")
        if self.end_time <= self.start_time:
            raise ValueError("end_time must be greater than start_time")
        return self


class CampaignProjectAction(BaseModel):
    name: str = Field(min_length=1, max_length=200)


class CampaignCreate(BaseModel):
    project_id: Optional[str] = None
    project_action: Optional[CampaignProjectAction] = None
    name: str = Field(min_length=1, max_length=200)
    brief: str = Field(min_length=1)
    objective: str
    audience: str
    key_message: str
    tone: str
    call_to_action: str
    channels: List[str]
    languages: List[str]
    due_date: Optional[datetime] = None
    status: CampaignStatus = CampaignStatus.draft
    selected_clips: List[CampaignClip] = []

    @model_validator(mode="after")
    def validate_project_choice(self):
        if bool(self.project_id) == bool(self.project_action):
            raise ValueError("Provide exactly one of project_id or project_action")
        return self


class CampaignUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=200)
    brief: Optional[str] = Field(default=None, min_length=1)
    objective: Optional[str] = None
    audience: Optional[str] = None
    key_message: Optional[str] = None
    tone: Optional[str] = None
    call_to_action: Optional[str] = None
    channels: Optional[List[str]] = None
    languages: Optional[List[str]] = None
    due_date: Optional[datetime] = None
    status: Optional[CampaignStatus] = None
    selected_clips: Optional[List[CampaignClip]] = None

    @model_validator(mode="after")
    def reject_null_for_non_nullable_fields(self):
        non_nullable = {
            "name",
            "brief",
            "objective",
            "audience",
            "key_message",
            "tone",
            "call_to_action",
            "channels",
            "languages",
            "status",
            "selected_clips",
        }
        invalid = [
            field
            for field in non_nullable
            if field in self.model_fields_set and getattr(self, field) is None
        ]
        if invalid:
            raise ValueError(
                f"These fields cannot be null: {', '.join(sorted(invalid))}"
            )
        return self


class CampaignDeliverableCreate(BaseModel):
    kind: CampaignDeliverableKind
    label: str = Field(min_length=1, max_length=200)
    channel: str = Field(min_length=1, max_length=100)
    language: str = Field(min_length=1, max_length=40)
    target_duration_seconds: Optional[float] = Field(default=None, gt=0)
    aspect_ratio: str = Field(min_length=1, max_length=40)
    notes: Optional[str] = None


class CampaignDeliverableUpdate(BaseModel):
    kind: Optional[CampaignDeliverableKind] = None
    label: Optional[str] = Field(default=None, min_length=1, max_length=200)
    channel: Optional[str] = Field(default=None, min_length=1, max_length=100)
    language: Optional[str] = Field(default=None, min_length=1, max_length=40)
    target_duration_seconds: Optional[float] = Field(default=None, gt=0)
    aspect_ratio: Optional[str] = Field(default=None, min_length=1, max_length=40)
    notes: Optional[str] = None

    @model_validator(mode="after")
    def reject_null_for_non_nullable_fields(self):
        non_nullable = {
            "kind",
            "label",
            "channel",
            "language",
            "aspect_ratio",
        }
        invalid = [
            field
            for field in non_nullable
            if field in self.model_fields_set and getattr(self, field) is None
        ]
        if invalid:
            raise ValueError(
                f"These fields cannot be null: {', '.join(sorted(invalid))}"
            )
        return self


class CampaignExecute(BaseModel):
    retry: bool = False


class CampaignJobReference(BaseModel):
    type: Literal["story_job", "reel_job", "graphics_generation", "llm_generation"]
    id: str


class CampaignDeliverableOut(BaseModel):
    id: str
    campaign_id: str
    kind: CampaignDeliverableKind
    label: str
    channel: str
    language: str
    target_duration_seconds: Optional[float] = None
    aspect_ratio: str
    notes: Optional[str] = None
    status: DeliverableStatus
    job_reference: Optional[CampaignJobReference] = None
    output_url: Optional[str] = None
    output_text: Optional[str] = None
    error: Optional[str] = None
    created_at: datetime
    updated_at: datetime


class CampaignOut(BaseModel):
    id: str
    project_id: str
    name: str
    brief: str
    objective: str
    audience: str
    key_message: str
    tone: str
    call_to_action: str
    channels: List[str]
    languages: List[str]
    due_date: Optional[datetime] = None
    status: CampaignStatus
    selected_clips: List[CampaignClip] = []
    deliverables: List[CampaignDeliverableOut] = []
    created_at: datetime
    updated_at: datetime


class CampaignEnvelope(BaseModel):
    data: CampaignOut


class CampaignListEnvelope(BaseModel):
    data: List[CampaignOut]


class CampaignDeliverableEnvelope(BaseModel):
    data: CampaignDeliverableOut


class ProjectChatMessageOut(BaseModel):
    id: str
    role: str
    content: Optional[str] = None
    status: str = "ready"
    cut_version: Optional[int] = None
    created_at: datetime


class ProjectChatMessageIn(BaseModel):
    content: str = Field(min_length=1, max_length=4000)


class CutClip(BaseModel):
    media_id: str
    filename: str
    start_time: float
    end_time: float
    snippet: Optional[str] = None
    thumbnail_url: Optional[str] = None
    locked: bool = False


class HighlightRenderIn(BaseModel):
    """Optional user-curated clip list and render options from the highlight preview."""
    clips: Optional[List[CutClip]] = None
    preset: Literal["original", "vertical"] = "original"
    burn_captions: bool = False
    max_clips: int = Field(default=8, ge=1, le=20)
    pace: Literal["fast", "normal", "cinematic"] = "normal"


class ProjectCutOut(BaseModel):
    version: int
    clips: List[CutClip] = []
    summary: Optional[str] = None
    source: str = "assistant"
    created_at: Optional[datetime] = None
    versions: List[int] = []


class CutUpdateIn(BaseModel):
    clips: List[CutClip]


class CutRevertIn(BaseModel):
    version: int


class ClipFeedbackIn(BaseModel):
    media_id: str
    start_time: float
    end_time: float
    rating: Literal[1, -1]
    snippet: Optional[str] = None


class ClipFeedbackOut(BaseModel):
    id: str
    media_id: str
    start_time: float
    end_time: float
    rating: int
    created_at: Optional[datetime] = None


class ClipFeedbackListOut(BaseModel):
    items: List[ClipFeedbackOut] = []


class CutRenderIn(BaseModel):
    preset: Literal["original", "vertical"] = "original"
    burn_captions: bool = False


class JobCleanupIn(BaseModel):
    statuses: Optional[List[str]] = None


class JobCleanupOut(BaseModel):
    deleted: int


class RetryFailedOut(BaseModel):
    retried: int


class JobStageStatsOut(BaseModel):
    job_type: str
    pending: int
    running: int
    success: int
    error: int


class JobStatsOut(BaseModel):
    assets_total: int
    assets_ready: int
    assets_processing: int
    assets_error: int
    jobs_pending: int
    jobs_running: int
    jobs_error: int
    stages: List[JobStageStatsOut]


# ── Graphics generator ────────────────────────────────────────────────────────

class GraphicsPresetOut(BaseModel):
    id: str
    name: str
    description: Optional[str] = None
    kind: str  # image | video
    source: str  # builtin | custom
    available: bool
    unavailable_reason: Optional[str] = None
    supports_negative: bool = False
    supports_size: bool = False
    supports_steps: bool = False
    supports_frames: bool = False
    supports_seed: bool = False
    default_width: Optional[int] = None
    default_height: Optional[int] = None
    default_steps: Optional[int] = None
    default_frames: Optional[int] = None


class GraphicsGenerateIn(BaseModel):
    preset_id: str
    prompt: str
    negative: Optional[str] = None
    width: Optional[int] = None
    height: Optional[int] = None
    steps: Optional[int] = None
    frames: Optional[int] = None
    seed: Optional[int] = None


class GraphicsGenerationOut(BaseModel):
    id: str
    kind: str
    preset_id: str
    preset_name: Optional[str] = None
    prompt: str
    negative: Optional[str] = None
    status: str
    progress: float
    queue_position: Optional[int] = None
    error_message: Optional[str] = None
    width: Optional[int] = None
    height: Optional[int] = None
    frames: Optional[int] = None
    seed: Optional[int] = None
    duration_seconds: Optional[float] = None
    output_url: Optional[str] = None
    thumbnail_url: Optional[str] = None
    media_id: Optional[str] = None
    created_at: datetime
    completed_at: Optional[datetime] = None


class GraphicsGenerationListOut(BaseModel):
    items: list[GraphicsGenerationOut]
    total: int


# ── Auth & users ──────────────────────────────────────────────────────────────

class LoginIn(BaseModel):
    username: str
    password: str
    # External tools (Premiere panel) set this to receive the session token
    # in the response body for Authorization: Bearer use.
    return_token: bool = False


class SessionUserOut(BaseModel):
    id: str
    username: str
    display_name: Optional[str] = None
    role: str
    # Only populated on login when the client asked for a bearer token.
    token: Optional[str] = None


class PasswordChangeIn(BaseModel):
    current_password: str
    new_password: str = Field(min_length=8, max_length=72)


SMS_CONSENT_TEXT = (
    "By checking this box, I agree to receive text messages from OBTV at the number provided, "
    "including one-time passcodes, service updates and downtime notices. Message frequency varies. "
    "Message and data rates may apply. Reply STOP to opt out or HELP for help."
)


class SmsConsentIn(BaseModel):
    phone: str = Field(min_length=7, max_length=32)
    opted_in: bool


class SmsConsentOut(BaseModel):
    phone: Optional[str] = None
    opted_in: bool = False
    consented_at: Optional[datetime] = None
    opted_out_at: Optional[datetime] = None
    consent_text: str = SMS_CONSENT_TEXT


class UserOut(BaseModel):
    id: str
    username: str
    display_name: Optional[str] = None
    role: str
    disabled: bool
    created_at: datetime
    last_seen: Optional[datetime] = None


class AuditLogOut(BaseModel):
    id: str
    created_at: datetime
    user_id: Optional[str] = None
    username: Optional[str] = None
    method: str
    path: str
    status_code: int
    ip: Optional[str] = None
    detail: Optional[str] = None


class AuditLogList(BaseModel):
    total: int
    items: list[AuditLogOut]


class UserCreateIn(BaseModel):
    username: str = Field(min_length=3, max_length=50, pattern=r"^[a-z0-9._-]+$")
    password: str = Field(min_length=8, max_length=72)
    role: Literal["admin", "user", "viewer"]
    display_name: Optional[str] = None


class UserUpdateIn(BaseModel):
    role: Optional[Literal["admin", "user", "viewer"]] = None
    display_name: Optional[str] = None
    disabled: Optional[bool] = None
    password: Optional[str] = Field(default=None, min_length=8, max_length=72)


# ── Ratings ───────────────────────────────────────────────────────────────────

class RatingRecordOut(BaseModel):
    id: str
    provider: str
    market: Optional[str] = None
    station: str
    program_title: str
    air_date: str
    start_time: Optional[str] = None
    end_time: Optional[str] = None
    rating: Optional[float] = None
    share: Optional[float] = None
    viewers: Optional[int] = None
    demo: Optional[dict] = None
    is_own: bool
    asset_id: Optional[str] = None
    asset_filename: Optional[str] = None
    import_id: Optional[str] = None


class RatingsListOut(BaseModel):
    items: List[RatingRecordOut]
    total: int


class RatingsKpisOut(BaseModel):
    record_count: int
    program_count: int
    avg_rating: Optional[float] = None
    avg_share: Optional[float] = None
    peak_viewers: Optional[int] = None


class RatingsTrendPointOut(BaseModel):
    date: str
    avg_rating: Optional[float] = None
    avg_share: Optional[float] = None
    total_viewers: Optional[int] = None


class RatingsStationShareOut(BaseModel):
    station: str
    is_own: bool
    avg_rating: Optional[float] = None
    avg_share: Optional[float] = None
    record_count: int


class RatingsTopProgramOut(BaseModel):
    program_title: str
    station: str
    airings: int
    avg_rating: Optional[float] = None
    avg_share: Optional[float] = None
    best_rating: Optional[float] = None


class RatingsOverviewOut(BaseModel):
    own_stations: List[str]
    kpis: RatingsKpisOut
    trend: List[RatingsTrendPointOut]
    station_shares: List[RatingsStationShareOut]
    top_programs: List[RatingsTopProgramOut]


class RatingsImportOut(BaseModel):
    id: str
    filename: str
    provider: str
    row_count: int
    error_count: int
    errors: Optional[List[str]] = None
    created_at: str


class RatingUpdateIn(BaseModel):
    # asset_id is tri-state: absent = no change, null = unlink, value = link.
    asset_id: Optional[str] = None
    model_config = {"extra": "forbid"}


class NotificationSettingsOut(BaseModel):
    alert_emails: List[str] = []
    ingest_emails: List[str] = []
    trends_emails: List[str] = []
    alerts_enabled: bool = True
    ingest_enabled: bool = True
    trends_enabled: bool = True
    ingest_hour: int = 7
    trends_hour: int = 8
    timezone: str = "America/Los_Angeles"
    email_configured: bool = False
    updated_at: Optional[datetime] = None
    updated_by: Optional[str] = None


class NotificationSettingsIn(BaseModel):
    alert_emails: List[str] = []
    ingest_emails: List[str] = []
    trends_emails: List[str] = []
    alerts_enabled: bool = True
    ingest_enabled: bool = True
    trends_enabled: bool = True
    ingest_hour: int = Field(7, ge=0, le=23)
    trends_hour: int = Field(8, ge=0, le=23)


class NotificationTestIn(BaseModel):
    kind: str = Field(..., pattern="^(alert|ingest|trends)$")


class NotificationTestOut(BaseModel):
    sent_to: List[str]


class MonitorCheckOut(BaseModel):
    name: str
    label: str
    status: str
    detail: Optional[str] = None
    last_checked_at: Optional[datetime] = None
    last_ok_at: Optional[datetime] = None
    down_since: Optional[datetime] = None


class NotificationSendOut(BaseModel):
    kind: str
    slot: str
    sent_at: datetime
    recipients: int
    error: Optional[str] = None


class MonitorStatusOut(BaseModel):
    checks: List[MonitorCheckOut]
    recent_sends: List[NotificationSendOut]
