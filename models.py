from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class TranscriptSegment:
    start: float
    end: float
    text: str


@dataclass(frozen=True)
class TranscriptDocument:
    source_url: str
    video_id: str
    video_title: str
    source_type: str
    language: str
    language_probability: float
    transcription_model: str
    duration_seconds: float
    text: str
    segments: list[TranscriptSegment]


@dataclass(frozen=True)
class VideoJob:
    """One video with its assigned questions and optional offline recovery source."""
    url: str
    questions: list[str]
    title: str | None = None
    media_file: str | None = None
    transcript_file: str | None = None


@dataclass(frozen=True)
class QuestionAnswer:
    question: str
    answer: str
    supported_by_transcript: bool
    supporting_timestamps: list[str] = field(default_factory=list)
    evidence_explanation: str = ""


@dataclass(frozen=True)
class CompletedVideo:
    document: TranscriptDocument
    answers: list[QuestionAnswer]


@dataclass(frozen=True)
class FailedVideo:
    url: str
    questions: list[str]
    error_message: str
