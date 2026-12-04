import uuid
from datetime import datetime, date
from sqlalchemy import String, Integer, Float, Boolean, Text, DateTime, Date, ForeignKey, JSON, BigInteger, Index, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.dialects.postgresql import UUID as PG_UUID, ARRAY, JSONB
from .database import Base


def gen_uuid() -> str:
    return str(uuid.uuid4())


class SourceAvailability(Base):
    __tablename__ = "source_availability"
    media_id: Mapped[str] = mapped_column(String, primary_key=True)
    status: Mapped[str] = mapped_column(String, nullable=False, default="unknown")
    checked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_available_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    missing_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class MediaAsset(Base):
    __tablename__ = "media_assets"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=gen_uuid)
    filename: Mapped[str] = mapped_column(String, nullable=False)
    original_path: Mapped[str | None] = mapped_column(String, nullable=True)
    # Hi-res original as the facility knows it (from Curator sidecar metadata)
    # when the ingested file is itself a Curator web proxy. Used by NLE exports.
    source_path: Mapped[str | None] = mapped_column(String, nullable=True)
    # Curator asset record (from dropped <assets> XML): the MAM's own asset id
    # and library folder path. Linked by matching WebProxyPath/name to media.
    curator_asset_id: Mapped[str | None] = mapped_column(String, nullable=True)
    curator_folder_path: Mapped[str | None] = mapped_column(String, nullable=True)
    # WebProxyPath from the panel link (\\host\...\Proxies\WebProxy\<date>\<clip>)
    # — source of truth for the gateway ISU streaming URL in NLE exports.
    curator_web_proxy_path: Mapped[str | None] = mapped_column(String, nullable=True)
    # Editor who clicked Curator's SendToOBTV action (user.realname in the
    # manifest). Audit attribution only; authentication remains internal.
    curator_requested_by: Mapped[str | None] = mapped_column(String, nullable=True)
    editorial_role: Mapped[str | None] = mapped_column(String, nullable=True)
    curator_confirmed_not_aired: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    curator_original_air_date: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    curator_last_air_date: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    curator_air_info_fetched_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    proxy_path: Mapped[str | None] = mapped_column(String, nullable=True)
    thumbnail_url: Mapped[str | None] = mapped_column(String, nullable=True)
    # Scrub sprite sheet: one JPEG grid of frames + timing metadata
    # ({interval, tile_width, tile_height, cols, rows, count}).
    sprite_url: Mapped[str | None] = mapped_column(String, nullable=True)
    sprite_meta: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    fps: Mapped[float | None] = mapped_column(Float, nullable=True)
    codec: Mapped[str | None] = mapped_column(String, nullable=True)
    file_size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    status: Mapped[str] = mapped_column(String, default="pending")
    processing_stage: Mapped[str | None] = mapped_column(String, nullable=True)
    processing_progress: Mapped[float | None] = mapped_column(Float, nullable=True)
    scene_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    speaker_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    highlight_url: Mapped[str | None] = mapped_column(String, nullable=True)
    social_scores: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    social_analysis: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    translated_languages: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    dubbed_languages: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    source_language_override: Mapped[str | None] = mapped_column(String, nullable=True)
    detected_language: Mapped[str | None] = mapped_column(String, nullable=True)
    language_detection: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    speaker_embeddings: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    qc_flags: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    synopsis: Mapped[str | None] = mapped_column(Text, nullable=True)
    creative: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    key_moments: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    topics: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    # Virtual library folder (media_folders.id); null = library root. No FK so
    # startup-migration column-add stays trivial; folder deletion nulls it out.
    folder_id: Mapped[str | None] = mapped_column(String, nullable=True)
    # Source file's modification time — the content's real-world date. Ingest
    # date (created_at) is meaningless for trends on a bulk-ingested archive.
    recorded_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, onupdate=datetime.utcnow)

    scenes: Mapped[list["Scene"]] = relationship("Scene", back_populates="asset", cascade="all, delete-orphan")
    transcript_segments: Mapped[list["TranscriptSegment"]] = relationship("TranscriptSegment", back_populates="asset", cascade="all, delete-orphan")
    face_clusters: Mapped[list["FaceCluster"]] = relationship("FaceCluster", back_populates="asset", cascade="all, delete-orphan")
    jobs: Mapped[list["ProcessingJob"]] = relationship("ProcessingJob", back_populates="asset", cascade="all, delete-orphan")


class MediaFolder(Base):
    """Virtual folders for organizing the media library (nestable via parent_id)."""
    __tablename__ = "media_folders"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=gen_uuid)
    name: Mapped[str] = mapped_column(String, nullable=False)
    parent_id: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class CuratorFolderSelection(Base):
    """Curator proxy-share folders an admin enabled for ingest.

    `path` is relative to the Curator proxy mount (e.g. "Shows/SMJ"). The
    watcher only ingests *_video.mp4 files that live under a selected folder;
    everything else on the share is scanned/browsable but left alone."""
    __tablename__ = "curator_folder_selections"

    path: Mapped[str] = mapped_column(String, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class CuratorAssetRecord(Base):
    """Curator <assets> XML records, persisted at link time so re-ingested
    media can be re-linked (and re-foldered) without the XML being dropped
    again — the watcher only re-posts XMLs when they change on disk."""
    __tablename__ = "curator_asset_records"

    asset_id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str | None] = mapped_column(String, nullable=True)
    web_proxy_path: Mapped[str | None] = mapped_column(String, nullable=True)
    folder_path: Mapped[str | None] = mapped_column(String, nullable=True)
    requested_by: Mapped[str | None] = mapped_column(String, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class CuratorInboxImport(Base):
    """Durable state for one Curator SendToOBTV request.

    The Curator asset id is the idempotency key. The XML file remains the
    recoverable transport until it is archived, while this row prevents a
    duplicate media record/job if Curator emits it twice or the watcher
    restarts during delivery.
    """
    __tablename__ = "curator_inbox_imports"

    asset_id: Mapped[str] = mapped_column(String, primary_key=True)
    manifest_name: Mapped[str | None] = mapped_column(String, nullable=True)
    name: Mapped[str | None] = mapped_column(String, nullable=True)
    web_proxy_path: Mapped[str | None] = mapped_column(String, nullable=True)
    folder_path: Mapped[str | None] = mapped_column(String, nullable=True)
    requested_by: Mapped[str | None] = mapped_column(String, nullable=True)
    media_id: Mapped[str | None] = mapped_column(String, nullable=True)
    job_id: Mapped[str | None] = mapped_column(String, nullable=True)
    status: Mapped[str] = mapped_column(String, default="received")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow, onupdate=datetime.utcnow
    )


class Marker(Base):
    """Editor selects/rejects and timecoded notes (plus AI-suggested beats)."""
    __tablename__ = "markers"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=gen_uuid)
    media_id: Mapped[str] = mapped_column(String, ForeignKey("media_assets.id", ondelete="CASCADE"), nullable=False)
    time: Mapped[float] = mapped_column(Float, nullable=False)
    end_time: Mapped[float | None] = mapped_column(Float, nullable=True)
    kind: Mapped[str] = mapped_column(String, default="marker")  # select | reject | marker
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    source: Mapped[str] = mapped_column(String, default="editor")  # editor | ai
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class Scene(Base):
    __tablename__ = "scenes"
    __table_args__ = (Index("ix_scenes_media_time", "media_id", "start_time", "end_time"),)

    id: Mapped[str] = mapped_column(String, primary_key=True, default=gen_uuid)
    media_id: Mapped[str] = mapped_column(String, ForeignKey("media_assets.id"), nullable=False)
    start_time: Mapped[float] = mapped_column(Float, nullable=False)
    end_time: Mapped[float] = mapped_column(Float, nullable=False)
    thumbnail_url: Mapped[str | None] = mapped_column(String, nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    embedding_id: Mapped[str | None] = mapped_column(String, nullable=True)

    asset: Mapped["MediaAsset"] = relationship("MediaAsset", back_populates="scenes")


class TranscriptRevision(Base):
    __tablename__ = "transcript_revisions"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    media_id: Mapped[str] = mapped_column(String, ForeignKey("media_assets.id"), nullable=False, index=True)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class TranscriptSegment(Base):
    __tablename__ = "transcript_segments"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=gen_uuid)
    media_id: Mapped[str] = mapped_column(String, ForeignKey("media_assets.id"), nullable=False)
    start_time: Mapped[float] = mapped_column(Float, nullable=False)
    end_time: Mapped[float] = mapped_column(Float, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    speaker: Mapped[str | None] = mapped_column(String, nullable=True)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    embedding_id: Mapped[str | None] = mapped_column(String, nullable=True)
    translations: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    sentiment: Mapped[float | None] = mapped_column(Float, nullable=True)  # -1..1
    emotion: Mapped[str | None] = mapped_column(String, nullable=True)

    asset: Mapped["MediaAsset"] = relationship("MediaAsset", back_populates="transcript_segments")


class FaceCluster(Base):
    __tablename__ = "face_clusters"

    cluster_id: Mapped[str] = mapped_column(String, primary_key=True, default=gen_uuid)
    media_id: Mapped[str] = mapped_column(String, ForeignKey("media_assets.id"), nullable=False)
    label: Mapped[str | None] = mapped_column(String, nullable=True)
    thumbnail_url: Mapped[str | None] = mapped_column(String, nullable=True)
    appearances: Mapped[list] = mapped_column(JSONB, default=list)
    embedding: Mapped[list | None] = mapped_column(JSONB, nullable=True)

    asset: Mapped["MediaAsset"] = relationship("MediaAsset", back_populates="face_clusters")


class Person(Base):
    __tablename__ = "people"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=gen_uuid)
    display_name: Mapped[str] = mapped_column(String, nullable=False)
    name_source: Mapped[str | None] = mapped_column(String, nullable=True)  # auto | manual
    thumbnail_url: Mapped[str | None] = mapped_column(String, nullable=True)
    face_embedding: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    voice_embedding: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    speech_style: Mapped[str | None] = mapped_column(Text, nullable=True)
    voice_preset: Mapped[str | None] = mapped_column(String, nullable=True)
    voice_settings: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    lipsync_reference_path: Mapped[str | None] = mapped_column(String, nullable=True)
    key_topics: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    face_search: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    # People control: lifecycle (active | held | archived | rejected), anchors
    # with a fixed centroid built only from confirmed samples, and derived
    # evidence used by the default hide rule. See identity_rules.py.
    status: Mapped[str] = mapped_column(String, default="active", server_default="active", nullable=False)
    held_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    status_changed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    anchor: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false", nullable=False)
    anchor_samples: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    name_hint: Mapped[str | None] = mapped_column(String, nullable=True)
    # Where name_hint came from. "legacy_transcript_guess" = a name removed by
    # the Duplicate names job: shown only, never applied, never used to match.
    name_hint_source: Mapped[str | None] = mapped_column(String, nullable=True)
    # Moved to "Not reviewed" by an editor: hidden from the Named tab until the
    # person is confirmed or renamed by hand.
    review_required: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false", nullable=False)
    on_screen_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    face_genericness: Mapped[float | None] = mapped_column(Float, nullable=True)
    quality_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    stats_updated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # When the "Review and confirm" grid was first shown for this person
    # (opened automatically once on the first visit to a named person).
    review_prompted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, onupdate=datetime.utcnow)

    appearances: Mapped[list["PersonAppearance"]] = relationship(
        "PersonAppearance", back_populates="person", cascade="all, delete-orphan"
    )


class PersonAppearance(Base):
    __tablename__ = "person_appearances"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=gen_uuid)
    person_id: Mapped[str] = mapped_column(String, ForeignKey("people.id", ondelete="CASCADE"), nullable=False)
    media_id: Mapped[str] = mapped_column(String, ForeignKey("media_assets.id", ondelete="CASCADE"), nullable=False)
    speaker_label: Mapped[str | None] = mapped_column(String, nullable=True)
    face_cluster_id: Mapped[str | None] = mapped_column(String, nullable=True)
    speaking_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    segment_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    first_spoken_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    # Merge provenance: {"person_id", "display_name", "name_source"} of the
    # original owner when this appearance arrived via a person merge.
    merged_from: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    # True when active speaker detection ran and this voice was never lip-synced
    # to an on-screen face in the asset (narration / voiceover).
    off_camera: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    person: Mapped["Person"] = relationship("Person", back_populates="appearances")
    asset: Mapped["MediaAsset"] = relationship("MediaAsset")


class VoiceSample(Base):
    __tablename__ = "voice_samples"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=gen_uuid)
    person_id: Mapped[str] = mapped_column(String, ForeignKey("people.id", ondelete="CASCADE"), nullable=False)
    source: Mapped[str] = mapped_column(String, nullable=False)  # segment | upload
    status: Mapped[str] = mapped_column(String, default="pending")  # pending | ready | error
    media_id: Mapped[str | None] = mapped_column(String, ForeignKey("media_assets.id", ondelete="SET NULL"), nullable=True)
    filename: Mapped[str | None] = mapped_column(String, nullable=True)
    start_time: Mapped[float | None] = mapped_column(Float, nullable=True)
    end_time: Mapped[float | None] = mapped_column(Float, nullable=True)
    duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    audio_path: Mapped[str | None] = mapped_column(String, nullable=True)  # normalized wav (ready)
    raw_path: Mapped[str | None] = mapped_column(String, nullable=True)  # original upload awaiting normalization
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class VoiceGeneration(Base):
    __tablename__ = "voice_generations"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=gen_uuid)
    person_id: Mapped[str] = mapped_column(String, ForeignKey("people.id", ondelete="CASCADE"), nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    language: Mapped[str] = mapped_column(String, default="en")
    status: Mapped[str] = mapped_column(String, default="pending")  # pending | running | success | error
    progress: Mapped[float] = mapped_column(Float, default=0.0)
    duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    audio_path: Mapped[str | None] = mapped_column(String, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    preset: Mapped[str | None] = mapped_column(String, nullable=True)
    settings: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    # MiniMax H3 lipsync video render (optional second stage)
    video_status: Mapped[str | None] = mapped_column(String, nullable=True)  # pending | running | success | error
    video_path: Mapped[str | None] = mapped_column(String, nullable=True)
    video_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    video_task_id: Mapped[str | None] = mapped_column(String, nullable=True)


class GraphicsGeneration(Base):
    __tablename__ = "graphics_generations"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=gen_uuid)
    preset_id: Mapped[str] = mapped_column(String, nullable=False)
    preset_name: Mapped[str | None] = mapped_column(String, nullable=True)
    kind: Mapped[str] = mapped_column(String, nullable=False)  # image | video
    prompt: Mapped[str] = mapped_column(Text, nullable=False)
    negative_prompt: Mapped[str | None] = mapped_column(Text, nullable=True)
    width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    steps: Mapped[int | None] = mapped_column(Integer, nullable=True)
    frames: Mapped[int | None] = mapped_column(Integer, nullable=True)
    seed: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    status: Mapped[str] = mapped_column(String, default="pending")  # pending | queued | running | success | error | cancelled
    progress: Mapped[float] = mapped_column(Float, default=0.0)
    queue_position: Mapped[int | None] = mapped_column(Integer, nullable=True)
    comfy_prompt_id: Mapped[str | None] = mapped_column(String, nullable=True)
    output_path: Mapped[str | None] = mapped_column(String, nullable=True)
    thumbnail_path: Mapped[str | None] = mapped_column(String, nullable=True)
    duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    params: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    media_id: Mapped[str | None] = mapped_column(String, ForeignKey("media_assets.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class LibraryInsight(Base):
    __tablename__ = "library_insights"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    headline: Mapped[str | None] = mapped_column(Text, nullable=True)
    insights: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    opportunities: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    coverage_gaps: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    generated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class ProcessingJob(Base):
    __tablename__ = "processing_jobs"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=gen_uuid)
    media_id: Mapped[str | None] = mapped_column(String, ForeignKey("media_assets.id"), nullable=True)
    job_type: Mapped[str] = mapped_column(String, nullable=False)
    status: Mapped[str] = mapped_column(String, default="pending")
    progress: Mapped[float | None] = mapped_column(Float, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    logs: Mapped[list] = mapped_column(JSONB, default=list)
    # Task kwargs beyond media_id/job_id (e.g. dub target_language) so retries
    # can re-enqueue with the exact same arguments.
    params: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    celery_task_id: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Soft-clear: "Clear finished" hides jobs from the global queue view but
    # keeps them for the per-asset Pipeline Jobs history.
    cleared_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    asset: Mapped["MediaAsset"] = relationship("MediaAsset", back_populates="jobs")


class RenderJob(Base):
    __tablename__ = "render_jobs"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=gen_uuid)
    media_id: Mapped[str] = mapped_column(String, ForeignKey("media_assets.id"), nullable=False)
    clip_list_id: Mapped[str | None] = mapped_column(String, nullable=True)
    project_id: Mapped[str | None] = mapped_column(String, nullable=True)
    label: Mapped[str | None] = mapped_column(String, nullable=True)
    start_time: Mapped[float] = mapped_column(Float, nullable=False)
    end_time: Mapped[float] = mapped_column(Float, nullable=False)
    preset: Mapped[str] = mapped_column(String, default="original")
    burn_captions: Mapped[bool] = mapped_column(Boolean, default=False)
    options: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    unreviewed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    status: Mapped[str] = mapped_column(String, default="pending")
    progress: Mapped[float] = mapped_column(Float, default=0.0)
    output_path: Mapped[str | None] = mapped_column(String, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    publish_status: Mapped[str | None] = mapped_column(String, nullable=True)
    publish_url: Mapped[str | None] = mapped_column(String, nullable=True)
    publish_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    publish_stats: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    asset: Mapped["MediaAsset"] = relationship("MediaAsset")


class ReelJob(Base):
    __tablename__ = "reel_jobs"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=gen_uuid)
    prompt: Mapped[str] = mapped_column(Text, nullable=False)
    media_id: Mapped[str | None] = mapped_column(String, nullable=True)
    project_id: Mapped[str | None] = mapped_column(String, nullable=True)
    target_duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    pace: Mapped[str | None] = mapped_column(String, nullable=True, default="normal")
    rating: Mapped[str | None] = mapped_column(String, nullable=True)
    # Studio cut revision this reel was rendered from (traceability).
    cut_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    candidate_clips: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    preset: Mapped[str] = mapped_column(String, default="original")
    burn_captions: Mapped[bool] = mapped_column(Boolean, default=False)
    unreviewed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    clips: Mapped[list] = mapped_column(JSONB, default=list)
    status: Mapped[str] = mapped_column(String, default="pending")
    progress: Mapped[float] = mapped_column(Float, default=0.0)
    output_path: Mapped[str | None] = mapped_column(String, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class StoryJob(Base):
    __tablename__ = "story_jobs"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=gen_uuid)
    prompt: Mapped[str | None] = mapped_column(Text, nullable=True)
    project_id: Mapped[str | None] = mapped_column(String, nullable=True)
    asset_ids: Mapped[list] = mapped_column(JSONB, default=list)
    status: Mapped[str] = mapped_column(String, default="pending")
    progress: Mapped[float] = mapped_column(Float, default=0.0)
    title: Mapped[str | None] = mapped_column(String, nullable=True)
    narrative: Mapped[str | None] = mapped_column(Text, nullable=True)
    script: Mapped[str | None] = mapped_column(Text, nullable=True)
    clip_list_id: Mapped[str | None] = mapped_column(String, nullable=True)
    target_duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    # Optional editorial windows supplied by Campaign Builder.  The story
    # worker constrains candidate mining to these ranges when present.
    clip_ranges: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class SearchHistory(Base):
    __tablename__ = "search_history"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=gen_uuid)
    query: Mapped[str] = mapped_column(Text, nullable=False)
    result_count: Mapped[int] = mapped_column(Integer, default=0)
    searched_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class SavedSearch(Base):
    """A named search the user saved. Results are computed live on each run,
    so the collection automatically grows as new assets are indexed."""
    __tablename__ = "saved_searches"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=gen_uuid)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    query: Mapped[str] = mapped_column(Text, nullable=False)
    search_type: Mapped[str] = mapped_column(String, default="combined")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class AIConversation(Base):
    __tablename__ = "ai_conversations"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=gen_uuid)
    title: Mapped[str | None] = mapped_column(String, nullable=True)
    archive_scope: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    messages: Mapped[list["AIMessage"]] = relationship("AIMessage", back_populates="conversation", cascade="all, delete-orphan")


class AIMessage(Base):
    __tablename__ = "ai_messages"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=gen_uuid)
    conversation_id: Mapped[str] = mapped_column(String, ForeignKey("ai_conversations.id"), nullable=False)
    role: Mapped[str] = mapped_column(String, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    citations: Mapped[list | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    # Set when the assistant CREATED a project from this turn — keeps the
    # "Open project" link alive when the conversation is reloaded.
    project_id: Mapped[str | None] = mapped_column(String, nullable=True)
    project_name: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    conversation: Mapped["AIConversation"] = relationship("AIConversation", back_populates="messages")


class Project(Base):
    __tablename__ = "projects"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=gen_uuid)
    name: Mapped[str] = mapped_column(String, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    script: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String, nullable=False, default="active", server_default="active")
    media_ids: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    # Per-asset usable region: {media_id: {"in": seconds, "out": seconds}}.
    # The Studio assistant only selects moments inside these ranges.
    media_ranges: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    target_runtime_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, onupdate=datetime.utcnow)


class ProjectChatMessage(Base):
    """Conversation turns for the chat-driven project editor."""
    __tablename__ = "project_chat_messages"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=gen_uuid)
    project_id: Mapped[str] = mapped_column(String, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    role: Mapped[str] = mapped_column(String, nullable=False)  # user | assistant
    content: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String, nullable=False, default="ready", server_default="ready")  # running | ready | error
    cut_version: Mapped[int | None] = mapped_column(Integer, nullable=True)  # revision produced by this turn
    # Acting user for Claude Studio turns; null for older and local-assistant rows.
    user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class ProjectCutRevision(Base):
    """Versioned draft cut (EDL) for a project's chat workspace."""
    __tablename__ = "project_cut_revisions"
    __table_args__ = (UniqueConstraint("project_id", "version", name="uq_cut_rev_project_version"),)

    id: Mapped[str] = mapped_column(String, primary_key=True, default=gen_uuid)
    project_id: Mapped[str] = mapped_column(String, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    clips: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    source: Mapped[str] = mapped_column(String, nullable=False, default="assistant", server_default="assistant")  # assistant | user | revert
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class ClipFeedback(Base):
    """Thumbs up/down on draft-cut clips. Downvoted spans become visual
    negative exemplars (their keyframe embeddings suppress similar footage in
    later searches) and are excluded from future candidates in the project."""
    __tablename__ = "clip_feedback"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=gen_uuid)
    project_id: Mapped[str] = mapped_column(String, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    media_id: Mapped[str] = mapped_column(String, ForeignKey("media_assets.id", ondelete="CASCADE"), nullable=False)
    start_time: Mapped[float] = mapped_column(Float, nullable=False)
    end_time: Mapped[float] = mapped_column(Float, nullable=False)
    rating: Mapped[int] = mapped_column(Integer, nullable=False)  # 1 = up, -1 = down
    snippet: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class TrendTopic(Base):
    """External trend signals (YouTube trending, SearXNG news momentum).

    Rows are replaced wholesale per source on every fetch; library-topic
    matches and asset counts are computed at read time in the trends router.
    """
    __tablename__ = "trend_topics"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=gen_uuid)
    source: Mapped[str] = mapped_column(String, nullable=False)  # youtube | web
    label: Mapped[str] = mapped_column(String, nullable=False)
    topic_key: Mapped[str | None] = mapped_column(String, nullable=True)  # web: normalized library topic key
    rank: Mapped[int | None] = mapped_column(Integer, nullable=True)
    score: Mapped[float | None] = mapped_column(Float, nullable=True)  # youtube: views; web: recent result count
    meta: Mapped[dict | None] = mapped_column(JSONB, nullable=True)  # url/channel/views/haystack or headlines
    fetched_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class IgTrendAccount(Base):
    """Instagram account found by automatic discovery (or added by an editor).

    status: candidate (awaiting validation) | tracked | rejected (judged off
    niche) | unavailable (not a business/creator account, or not found) |
    excluded (editor opt-out; never re-tracked automatically).
    """
    __tablename__ = "ig_trend_accounts"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=gen_uuid)
    username: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    ig_user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    name: Mapped[str | None] = mapped_column(String, nullable=True)
    biography: Mapped[str | None] = mapped_column(Text, nullable=True)
    profile_picture_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    followers: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    media_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String, nullable=False, default="candidate", index=True)
    origin: Mapped[str] = mapped_column(String, nullable=False, default="web_search")  # web_search | mention | manual
    discovered_via: Mapped[str | None] = mapped_column(Text, nullable=True)
    relevance: Mapped[float | None] = mapped_column(Float, nullable=True)  # 0..100, AI judgement
    relevance_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)


class IgTrendPost(Base):
    """A post/Reel from a tracked account; latest metrics plus AI relevance."""
    __tablename__ = "ig_trend_posts"

    id: Mapped[str] = mapped_column(String, primary_key=True)  # Instagram media id
    account_id: Mapped[str] = mapped_column(
        String, ForeignKey("ig_trend_accounts.id", ondelete="CASCADE"), nullable=False, index=True)
    permalink: Mapped[str | None] = mapped_column(Text, nullable=True)
    caption: Mapped[str | None] = mapped_column(Text, nullable=True)
    media_type: Mapped[str | None] = mapped_column(String, nullable=True)
    media_product_type: Mapped[str | None] = mapped_column(String, nullable=True)
    media_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    thumbnail_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    posted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    likes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    comments: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    views: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    transcript: Mapped[str | None] = mapped_column(Text, nullable=True)
    transcript_status: Mapped[str | None] = mapped_column(String, nullable=True)
    transcribed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    last_fetched_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    relevance: Mapped[float | None] = mapped_column(Float, nullable=True)
    relevance_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    theme: Mapped[str | None] = mapped_column(Text, nullable=True)
    scored_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class IgTrendPostSnapshot(Base):
    """Point-in-time engagement for one post; momentum is measured from these."""
    __tablename__ = "ig_trend_post_snapshots"
    __table_args__ = (Index("ix_ig_trend_post_snapshots_post_time", "post_id", "fetched_at"),)

    id: Mapped[str] = mapped_column(String, primary_key=True, default=gen_uuid)
    post_id: Mapped[str] = mapped_column(
        String, ForeignKey("ig_trend_posts.id", ondelete="CASCADE"), nullable=False)
    fetched_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    likes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    comments: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    views: Mapped[int | None] = mapped_column(BigInteger, nullable=True)


class TrendOpportunity(Base):
    """A relevant recent post matched to finished library episodes.

    status: new | saved | dismissed | sent (a Studio project was created).
    momentum_state: measuring | rising | steady | cooling | older — measured from
    snapshots only, never from lifetime totals.
    """
    __tablename__ = "trend_opportunities"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=gen_uuid)
    post_id: Mapped[str] = mapped_column(
        String, ForeignKey("ig_trend_posts.id", ondelete="CASCADE"), nullable=False, unique=True)
    status: Mapped[str] = mapped_column(String, nullable=False, default="new", index=True)
    momentum_state: Mapped[str] = mapped_column(String, nullable=False, default="measuring")
    momentum: Mapped[float | None] = mapped_column(Float, nullable=True)  # recent velocity / account baseline
    velocity_per_hour: Mapped[float | None] = mapped_column(Float, nullable=True)
    baseline_per_hour: Mapped[float | None] = mapped_column(Float, nullable=True)
    accelerating: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    matches: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    matched_theme: Mapped[str | None] = mapped_column(Text, nullable=True)
    matched_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    project_id: Mapped[str | None] = mapped_column(String, nullable=True)
    updated_by: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class SocialInsight(Base):
    """Persisted result of a Socials AI-insights run (latest row wins)."""
    __tablename__ = "social_insights"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=gen_uuid)
    generated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)
    working: Mapped[list] = mapped_column(JSONB, default=list)
    not_working: Mapped[list] = mapped_column(JSONB, default=list)
    recommendations: Mapped[list] = mapped_column(JSONB, default=list)
    model_used: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class SocialChannelAnalysis(Base):
    """Latest n8n analyze-channel result for a channel (one row per channel).

    The economics/projection columns below are retained solely for compatibility
    with rows written by the v1 application.  v2 never reads or writes them.
    In particular, ``mcn_share_percent`` is a historical database column and is
    intentionally not exposed by the API.
    """
    __tablename__ = "social_channel_analyses"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=gen_uuid)
    channel_id: Mapped[str] = mapped_column(
        String, ForeignKey("social_channels.id", ondelete="CASCADE"),
        nullable=False, unique=True, index=True)
    status: Mapped[str] = mapped_column(String, nullable=False, default="running")  # running|ready|error
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    analyzed_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    subs3: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    subs6: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    subs12: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    ai_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    ai_recommendations: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    est_monthly_revenue: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    margin_percent: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    # Historical v1 column.  Do not use for v2 analysis or drop from live DBs.
    mcn_share_percent: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    risk_level: Mapped[str] = mapped_column(String, default="unknown", nullable=False)
    top_videos: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    # Structured sections parsed out of n8n's markdown narrative.
    ai_sections: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    # Averages over the 10 most recent uploads (YouTube Data API v3).
    avg_views: Mapped[float | None] = mapped_column(Float, nullable=True)
    avg_likes: Mapped[float | None] = mapped_column(Float, nullable=True)
    avg_comments: Mapped[float | None] = mapped_column(Float, nullable=True)
    engagement_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    # v2 authoritative n8n payload.  Keep the complete measured object so
    # newly added nullable metrics do not require a database migration.
    analysis_metrics: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    data_warnings: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    analysis_version: Mapped[int | None] = mapped_column(Integer, nullable=True)


class SocialProgram(Base):
    """A show/program grouping its social channels (Praise, Better Together, ...)."""
    __tablename__ = "social_programs"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=gen_uuid)
    name: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class SocialChannel(Base):
    """One platform account attached to a program (YouTube/Instagram/Facebook/TikTok)."""
    __tablename__ = "social_channels"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=gen_uuid)
    program_id: Mapped[str] = mapped_column(String, ForeignKey("social_programs.id", ondelete="CASCADE"), nullable=False)
    platform: Mapped[str] = mapped_column(String, nullable=False)  # youtube | instagram | facebook | tiktok
    handle: Mapped[str] = mapped_column(String, nullable=False)
    url: Mapped[str | None] = mapped_column(String, nullable=True)
    external_id: Mapped[str | None] = mapped_column(String, nullable=True)  # resolved on first successful sync
    display_name: Mapped[str | None] = mapped_column(String, nullable=True)
    avatar_url: Mapped[str | None] = mapped_column(String, nullable=True)
    last_sync_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_error: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class SocialChannelSnapshot(Base):
    """Point-in-time channel-level metrics; one row per channel per sync."""
    __tablename__ = "social_channel_snapshots"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=gen_uuid)
    channel_id: Mapped[str] = mapped_column(String, ForeignKey("social_channels.id", ondelete="CASCADE"), nullable=False, index=True)
    fetched_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)
    followers: Mapped[int | None] = mapped_column(Integer, nullable=True)
    total_views: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    posts_count: Mapped[int | None] = mapped_column(Integer, nullable=True)


class SocialPost(Base):
    """Per-post/video performance; upserted by (channel_id, external_id) each sync."""
    __tablename__ = "social_posts"
    __table_args__ = (UniqueConstraint("channel_id", "external_id", name="uq_social_posts_channel_ext"),)

    id: Mapped[str] = mapped_column(String, primary_key=True, default=gen_uuid)
    channel_id: Mapped[str] = mapped_column(String, ForeignKey("social_channels.id", ondelete="CASCADE"), nullable=False, index=True)
    platform: Mapped[str] = mapped_column(String, nullable=False)
    external_id: Mapped[str] = mapped_column(String, nullable=False)
    title: Mapped[str | None] = mapped_column(String, nullable=True)
    url: Mapped[str | None] = mapped_column(String, nullable=True)
    thumbnail_url: Mapped[str | None] = mapped_column(String, nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    views: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    likes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    comments: Mapped[int | None] = mapped_column(Integer, nullable=True)
    shares: Mapped[int | None] = mapped_column(Integer, nullable=True)
    fetched_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class ClipList(Base):
    __tablename__ = "clip_lists"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=gen_uuid)
    name: Mapped[str] = mapped_column(String, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    project_id: Mapped[str | None] = mapped_column(String, nullable=True)
    locked: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    clips: Mapped[list["Clip"]] = relationship("Clip", back_populates="clip_list", cascade="all, delete-orphan", order_by="Clip.position")


class Clip(Base):
    __tablename__ = "clips"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=gen_uuid)
    clip_list_id: Mapped[str] = mapped_column(String, ForeignKey("clip_lists.id"), nullable=False)
    media_id: Mapped[str] = mapped_column(String, ForeignKey("media_assets.id"), nullable=False)
    start_time: Mapped[float] = mapped_column(Float, nullable=False)
    end_time: Mapped[float] = mapped_column(Float, nullable=False)
    label: Mapped[str | None] = mapped_column(String, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    approved: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    match_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    position: Mapped[int] = mapped_column(Integer, default=0)

    clip_list: Mapped["ClipList"] = relationship("ClipList", back_populates="clips")
    asset: Mapped["MediaAsset"] = relationship("MediaAsset")


class AuditLog(Base):
    """Who did what: one row per mutating API request (plus logins)."""
    __tablename__ = "audit_logs"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=gen_uuid)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)
    user_id: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    username: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    method: Mapped[str] = mapped_column(String, nullable=False)
    path: Mapped[str] = mapped_column(Text, nullable=False)
    status_code: Mapped[int] = mapped_column(Integer, nullable=False)
    ip: Mapped[str | None] = mapped_column(String, nullable=True)
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)


class IdentitySetting(Base):
    """Small key/value store for identification (e.g. the library's mean face
    direction used to score face genericness)."""
    __tablename__ = "identity_settings"

    key: Mapped[str] = mapped_column(String, primary_key=True)
    value: Mapped[list | dict | None] = mapped_column(JSONB, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class PersonPairDecision(Base):
    """A reviewer's answer to "Same person?". 'different' pairs are never
    proposed again by the queue or the merge job."""
    __tablename__ = "person_pair_decisions"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=gen_uuid)
    person_a: Mapped[str] = mapped_column(String, nullable=False, index=True)
    person_b: Mapped[str] = mapped_column(String, nullable=False, index=True)
    decision: Mapped[str] = mapped_column(String, nullable=False)  # same | different
    decided_by: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class PersonNameEquivalence(Base):
    """An editor-approved spelling variant ("Alan Jackson" ≡ "Allen Jackson").
    Keys are normalize_name() values; the canonical spelling is the confirmed
    person's. Reports and identify's name matching group spellings by it.
    Names are never rewritten because of it."""
    __tablename__ = "person_name_equivalences"

    alias_key: Mapped[str] = mapped_column(String, primary_key=True)
    alias_name: Mapped[str] = mapped_column(String, nullable=False)
    canonical_key: Mapped[str] = mapped_column(String, nullable=False, index=True)
    canonical_name: Mapped[str] = mapped_column(String, nullable=False)
    approved_by: Mapped[str | None] = mapped_column(String, nullable=True)
    report_id: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class PersonNameRemoval(Base):
    """One "Remove name" (Select mode, or a duplicate-names group marked
    "None of these are this person"). Kept for undo, per batch or per person."""
    __tablename__ = "person_name_removals"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=gen_uuid)
    batch_id: Mapped[str] = mapped_column(String, nullable=False, index=True)
    person_id: Mapped[str] = mapped_column(String, nullable=False, index=True)
    old_name: Mapped[str] = mapped_column(String, nullable=False)
    old_name_source: Mapped[str | None] = mapped_column(String, nullable=True)
    old_anchor: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    new_name: Mapped[str] = mapped_column(String, nullable=False)
    via: Mapped[str] = mapped_column(String, nullable=False)
    created_by: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    undone_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class PersonRejectedName(Base):
    """A name an editor said belongs to none of the people carrying it.
    Identification never gives it (or an approved spelling of it) to anyone
    from a transcript; it is kept only as a legacy suggestion. Key is the
    normalize_name() value, canonical through person_name_equivalences."""
    __tablename__ = "person_rejected_names"

    name_key: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    batch_id: Mapped[str | None] = mapped_column(String, nullable=True)
    report_id: Mapped[str | None] = mapped_column(String, nullable=True)
    rejected_by: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class ActiveSpeakerRun(Base):
    """One active-speaker-detection pass over an asset. Its presence tells
    identify that speaker↔face links may only come from lip-sync evidence."""
    __tablename__ = "active_speaker_runs"

    media_id: Mapped[str] = mapped_column(String, ForeignKey("media_assets.id", ondelete="CASCADE"), primary_key=True)
    model: Mapped[str] = mapped_column(String, nullable=False)
    windows_tested: Mapped[int] = mapped_column(Integer, default=0)
    summary: Mapped[dict | None] = mapped_column(JSONB, nullable=True)  # per speaker: tested/visible/synced windows
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class SpeakerFaceSync(Base):
    """Lip-sync evidence: how often a diarized speaker's speech was in sync
    with a given face cluster's lips in one asset."""
    __tablename__ = "speaker_face_sync"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=gen_uuid)
    media_id: Mapped[str] = mapped_column(String, ForeignKey("media_assets.id", ondelete="CASCADE"), nullable=False, index=True)
    speaker_label: Mapped[str] = mapped_column(String, nullable=False)
    face_cluster_id: Mapped[str] = mapped_column(String, nullable=False)
    synced_windows: Mapped[int] = mapped_column(Integer, default=0)
    synced_seconds: Mapped[float] = mapped_column(Float, default=0.0)
    mean_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class PeopleMaintenanceReport(Base):
    """Dry-run report for a manual people maintenance job (merge | cleanup).
    Nothing changes until an admin applies a reviewed report."""
    __tablename__ = "people_maintenance_reports"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=gen_uuid)
    kind: Mapped[str] = mapped_column(String, nullable=False)  # merge | cleanup
    status: Mapped[str] = mapped_column(String, nullable=False, default="ready")  # ready | applied | stale
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    created_by: Mapped[str | None] = mapped_column(String, nullable=True)
    params: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    report: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    applied_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    applied_by: Mapped[str | None] = mapped_column(String, nullable=True)
    result: Mapped[dict | None] = mapped_column(JSONB, nullable=True)


class EditorialRecord(Base):
    """Organization only: never grants or restricts access to source media."""
    __tablename__ = "editorial_records"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    kind: Mapped[str] = mapped_column(String, nullable=False, index=True)
    owner_id: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    data: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=gen_uuid)
    username: Mapped[str] = mapped_column(String, unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String, nullable=False)
    display_name: Mapped[str | None] = mapped_column(String, nullable=True)
    role: Mapped[str] = mapped_column(String, nullable=False, default="user")  # admin | user | viewer
    disabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    sessions: Mapped[list["UserSession"]] = relationship("UserSession", back_populates="user", cascade="all, delete-orphan")


class UserEmail(Base):
    """Additive identity data: avoids startup ALTER locks on the users table."""
    __tablename__ = "user_emails"
    user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    email: Mapped[str] = mapped_column(String(254), unique=True, nullable=False)


class UserSmsConsent(Base):
    """Per-user SMS opt-in record; keeps consent proof (text, time, IP) for carrier/TCR audits."""
    __tablename__ = "user_sms_consents"
    user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    phone: Mapped[str] = mapped_column(String(20), nullable=False)
    opted_in: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    consent_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    consented_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    consent_ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    opted_out_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, nullable=False)


class AccountLink(Base):
    __tablename__ = "account_links"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=gen_uuid)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    purpose: Mapped[str] = mapped_column(String, nullable=False)
    email: Mapped[str] = mapped_column(String(254), nullable=False, index=True)
    user_id: Mapped[str | None] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=True)
    role: Mapped[str | None] = mapped_column(String, nullable=True)
    status: Mapped[str] = mapped_column(String, nullable=False, default="pending")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)


class AccountRateLimit(Base):
    __tablename__ = "account_rate_limits"
    key: Mapped[str] = mapped_column(String, primary_key=True)
    hits: Mapped[int] = mapped_column(Integer, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)


class UserSession(Base):
    __tablename__ = "user_sessions"

    token_hash: Mapped[str] = mapped_column(String, primary_key=True)  # sha256 of the cookie token
    user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id"), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    last_seen: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    user: Mapped["User"] = relationship("User", back_populates="sessions")


class RatingsImportBatch(Base):
    """One imported ratings file (CSV today; a measurement API later)."""
    __tablename__ = "ratings_imports"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=gen_uuid)
    filename: Mapped[str] = mapped_column(String, nullable=False)
    provider: Mapped[str] = mapped_column(String, nullable=False, default="manual")
    row_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    records: Mapped[list["RatingRecord"]] = relationship(
        "RatingRecord", back_populates="import_batch", cascade="all, delete-orphan"
    )


class RatingRecord(Base):
    """A single audience-measurement data point (one program airing on one station).

    Provider-agnostic: `provider` + `import_id` are the seam for adding an
    automated measurement-API ingest later without schema changes. `is_own` is
    NOT stored — it is computed at read time from the OWN_STATIONS env.
    """
    __tablename__ = "ratings_records"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=gen_uuid)
    import_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("ratings_imports.id", ondelete="CASCADE"), nullable=True
    )
    provider: Mapped[str] = mapped_column(String, nullable=False, default="manual")
    market: Mapped[str | None] = mapped_column(String, nullable=True)
    station: Mapped[str] = mapped_column(String, nullable=False)
    program_title: Mapped[str] = mapped_column(String, nullable=False)
    air_date: Mapped[date] = mapped_column(Date, nullable=False)
    start_time: Mapped[str | None] = mapped_column(String, nullable=True)  # "HH:MM"
    end_time: Mapped[str | None] = mapped_column(String, nullable=True)  # "HH:MM"
    rating: Mapped[float | None] = mapped_column(Float, nullable=True)
    share: Mapped[float | None] = mapped_column(Float, nullable=True)
    viewers: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    demo: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    asset_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("media_assets.id", ondelete="SET NULL"), nullable=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    import_batch: Mapped["RatingsImportBatch | None"] = relationship(
        "RatingsImportBatch", back_populates="records"
    )
    asset: Mapped["MediaAsset | None"] = relationship("MediaAsset")

    __table_args__ = (
        Index("ix_ratings_records_air_date_station", "air_date", "station"),
        Index("ix_ratings_records_import_id", "import_id"),
    )


class Campaign(Base):
    """Persisted campaign brief and its link to an editorial Project.

    Campaign deletion is intentionally independent of the linked Project and
    source media.  Selected clip metadata is snapshotted here so a campaign
    remains reproducible even when library search results change.
    """

    __tablename__ = "campaigns"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=gen_uuid)
    project_id: Mapped[str] = mapped_column(String, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    brief: Mapped[str] = mapped_column(Text, nullable=False)
    objective: Mapped[str] = mapped_column(Text, nullable=False)
    audience: Mapped[str] = mapped_column(Text, nullable=False)
    key_message: Mapped[str] = mapped_column(Text, nullable=False)
    tone: Mapped[str] = mapped_column(Text, nullable=False)
    call_to_action: Mapped[str] = mapped_column(Text, nullable=False)
    channels: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    languages: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    due_date: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    status: Mapped[str] = mapped_column(String, nullable=False, default="draft")
    selected_clips: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    created_by: Mapped[str | None] = mapped_column(String, nullable=True)
    updated_by: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow, onupdate=datetime.utcnow
    )

    deliverables: Mapped[list["CampaignDeliverable"]] = relationship(
        "CampaignDeliverable",
        back_populates="campaign",
        cascade="all, delete-orphan",
        order_by="CampaignDeliverable.created_at",
    )


class CampaignDeliverable(Base):
    """One real generation target belonging to a campaign.

    `job_reference` points at the existing StoryJob, ReelJob, or
    GraphicsGeneration row.  Social-copy executions use a durable generation
    id for the existing LLM helper invocation and persist the returned text.
    `execution_lock` and `idempotency_key` are persisted so a process restart
    cannot silently dispatch a second job for the same deliverable.
    """

    __tablename__ = "campaign_deliverables"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=gen_uuid)
    campaign_id: Mapped[str] = mapped_column(
        String, ForeignKey("campaigns.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kind: Mapped[str] = mapped_column(String, nullable=False)
    label: Mapped[str] = mapped_column(String, nullable=False)
    channel: Mapped[str] = mapped_column(String, nullable=False)
    language: Mapped[str] = mapped_column(String, nullable=False)
    target_duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    aspect_ratio: Mapped[str] = mapped_column(String, nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String, nullable=False, default="pending")
    job_reference: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    output_url: Mapped[str | None] = mapped_column(String, nullable=True)
    output_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String, nullable=True)
    execution_lock: Mapped[str | None] = mapped_column(String, nullable=True)
    execution_started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    execution_attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    dispatch_state: Mapped[str] = mapped_column(
        String, nullable=False, default="not_started"
    )
    created_by: Mapped[str | None] = mapped_column(String, nullable=True)
    updated_by: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow, onupdate=datetime.utcnow
    )

    campaign: Mapped["Campaign"] = relationship(
        "Campaign", back_populates="deliverables"
    )


class NotificationSettings(Base):
    """Single row (id='default'): who receives down alerts and the two daily reports."""
    __tablename__ = "notification_settings"
    id: Mapped[str] = mapped_column(String, primary_key=True, default="default")
    alert_emails: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    ingest_emails: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    trends_emails: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    alerts_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    ingest_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    trends_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    ingest_hour: Mapped[int] = mapped_column(Integer, nullable=False, default=7)   # America/Los_Angeles
    trends_hour: Mapped[int] = mapped_column(Integer, nullable=False, default=8)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    updated_by: Mapped[str | None] = mapped_column(String, nullable=True)


class MonitorCheck(Base):
    """Latest state of one health check. Worker checks are learned on first sight."""
    __tablename__ = "monitor_checks"
    name: Mapped[str] = mapped_column(String, primary_key=True)
    label: Mapped[str] = mapped_column(String, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False, default="unknown")  # up | down | unknown
    fails: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_ok_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    down_since: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class MonitorEvent(Base):
    """Down / recovered transitions; feeds the daily system report."""
    __tablename__ = "monitor_events"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=gen_uuid)
    check_name: Mapped[str] = mapped_column(String, nullable=False, index=True)
    label: Mapped[str] = mapped_column(String, nullable=False)
    kind: Mapped[str] = mapped_column(String, nullable=False)  # down | up
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)
    emailed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class NotificationSend(Base):
    """One row per scheduled report slot; the primary key prevents double sends."""
    __tablename__ = "notification_sends"
    kind: Mapped[str] = mapped_column(String, primary_key=True)   # ingest | trends
    slot: Mapped[str] = mapped_column(String, primary_key=True)   # local date YYYY-MM-DD
    sent_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    recipients: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)


class IdentifyRelinkRun(Base):
    """Identify-only run: re-links voices and faces from lip-sync results on
    the people already attached to each asset. Never creates, deletes,
    renames, unnames or merges anyone."""
    __tablename__ = "identify_relink_runs"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=gen_uuid)
    scope_kind: Mapped[str] = mapped_column(String, nullable=False)  # assets | person | library
    scope: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    status: Mapped[str] = mapped_column(String, nullable=False, default="running")  # running | paused | completed
    total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_by: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    paused_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class IdentifyRelinkItem(Base):
    __tablename__ = "identify_relink_items"
    __table_args__ = (
        UniqueConstraint("run_id", "media_id", name="uq_identify_relink_item"),
        Index("ix_identify_relink_items_run_status", "run_id", "status"),
    )

    id: Mapped[str] = mapped_column(String, primary_key=True, default=gen_uuid)
    run_id: Mapped[str] = mapped_column(String, ForeignKey("identify_relink_runs.id", ondelete="CASCADE"), nullable=False)
    media_id: Mapped[str] = mapped_column(String, nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String, nullable=False, default="pending")  # pending | queued | done | skipped | error
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    queued_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    result: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)


class IdentifyRelinkChange(Base):
    """One change an identify-only run made, saved so the run can be undone.

    kind: update (before/after clip fields) | delete (before = the whole clip)
    | insert (after = the clip the second pass added) | person (a Person N the
    second pass created; after = its state when created). undo holds the
    outcome once the run is undone ({"status": ..., "reason": ...}).
    """
    __tablename__ = "identify_relink_changes"
    __table_args__ = (Index("ix_identify_relink_changes_item", "item_id"),
                      Index("ix_identify_relink_changes_run_kind", "run_id", "kind"))

    id: Mapped[str] = mapped_column(String, primary_key=True, default=gen_uuid)
    run_id: Mapped[str] = mapped_column(String, ForeignKey("identify_relink_runs.id", ondelete="CASCADE"), nullable=False)
    item_id: Mapped[str] = mapped_column(String, nullable=False)
    media_id: Mapped[str] = mapped_column(String, nullable=False)
    seq: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    kind: Mapped[str] = mapped_column(String, nullable=False)
    appearance_id: Mapped[str | None] = mapped_column(String, nullable=True)
    person_id: Mapped[str | None] = mapped_column(String, nullable=True)
    before: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    after: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    undo: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
