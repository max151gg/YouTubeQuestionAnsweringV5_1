from __future__ import annotations

import html
import re
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from faster_whisper import WhisperModel
from youtube_transcript_api import YouTubeTranscriptApi
from yt_dlp import YoutubeDL
from yt_dlp.utils import DownloadError

from models import TranscriptDocument, TranscriptSegment, VideoJob


class YouTubeProcessingError(RuntimeError):
    pass


class OnlineAccessBlockedError(YouTubeProcessingError):
    """Signals that continuing the same automated online route may worsen blocking."""


@dataclass(frozen=True)
class YouTubeReference:
    video_id: str
    normalized_url: str
    start_seconds: float


def _parse_time_value(value: str | None) -> float:
    if not value:
        return 0.0
    value = value.strip().lower()
    if value.isdigit():
        return float(value)
    match = re.fullmatch(
        r"(?:(?P<h>\d+)h)?(?:(?P<m>\d+)m)?(?:(?P<s>\d+(?:\.\d+)?)s?)?",
        value,
    )
    if not match:
        return 0.0
    return (
        float(match.group("h") or 0) * 3600
        + float(match.group("m") or 0) * 60
        + float(match.group("s") or 0)
    )


def parse_youtube_reference(url_or_id: str) -> YouTubeReference:
    value = url_or_id.strip()
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", value):
        return YouTubeReference(
            video_id=value,
            normalized_url=f"https://www.youtube.com/watch?v={value}",
            start_seconds=0.0,
        )

    parsed = urlparse(value)
    host = parsed.netloc.lower().replace("www.", "")
    query = parse_qs(parsed.query)
    candidate = ""

    if host == "youtu.be":
        candidate = parsed.path.strip("/").split("/")[0]
    elif host in {"youtube.com", "m.youtube.com", "music.youtube.com"}:
        if parsed.path == "/watch":
            candidate = query.get("v", [""])[0]
        elif parsed.path.startswith(("/shorts/", "/live/", "/embed/")):
            parts = parsed.path.strip("/").split("/")
            candidate = parts[1] if len(parts) > 1 else ""

    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", candidate):
        raise ValueError("A valid YouTube link could not be recognized.")

    start_seconds = _parse_time_value(
        (query.get("t") or query.get("start") or [""])[0]
    )
    return YouTubeReference(
        video_id=candidate,
        normalized_url=f"https://www.youtube.com/watch?v={candidate}",
        start_seconds=start_seconds,
    )


def extract_youtube_video_id(url_or_id: str) -> str:
    return parse_youtube_reference(url_or_id).video_id


def clean_text(text: str) -> str:
    without_tags = re.sub(r"<[^>]+>", "", html.unescape(text))
    return re.sub(r"\s+", " ", without_tags).strip()


def _trim_to_link_start(
    document: TranscriptDocument,
    start_seconds: float,
) -> TranscriptDocument:
    """Use the timestamp in shared YouTube links, e.g. ?t=248, when provided."""
    if start_seconds <= 0:
        return document
    remaining = [
        segment for segment in document.segments if segment.end >= start_seconds
    ]
    if not remaining:
        return document
    return TranscriptDocument(
        source_url=document.source_url,
        video_id=document.video_id,
        video_title=document.video_title,
        source_type=document.source_type,
        language=document.language,
        language_probability=document.language_probability,
        transcription_model=document.transcription_model,
        duration_seconds=document.duration_seconds,
        text=" ".join(segment.text for segment in remaining).strip(),
        segments=remaining,
    )


class WhisperMediaTranscriber:
    def __init__(self, model_size: str) -> None:
        self.model_size = model_size
        self.model = WhisperModel(model_size, device="cpu", compute_type="int8")

    def transcribe(
        self,
        media_path: str | Path,
        source_url: str,
        video_id: str,
        title: str,
        language: str | None,
        source_type: str,
    ) -> TranscriptDocument:
        path = Path(media_path)
        if not path.exists():
            raise FileNotFoundError(f"Local media file was not found: {path}")

        generated_segments, info = self.model.transcribe(
            str(path),
            language=language,
            beam_size=5,
            vad_filter=True,
        )
        segments: list[TranscriptSegment] = []
        for segment in generated_segments:
            text = segment.text.strip()
            if text:
                segments.append(
                    TranscriptSegment(
                        start=float(segment.start),
                        end=float(segment.end),
                        text=text,
                    )
                )
        if not segments:
            raise YouTubeProcessingError("No speech was detected in the selected media file.")

        duration = float(getattr(info, "duration", 0.0) or segments[-1].end)
        return TranscriptDocument(
            source_url=source_url,
            video_id=video_id,
            video_title=title,
            source_type=source_type,
            language=getattr(info, "language", language or "unknown"),
            language_probability=float(getattr(info, "language_probability", 0.0) or 0.0),
            transcription_model=f"faster-whisper/{self.model_size}",
            duration_seconds=duration,
            text=" ".join(segment.text for segment in segments),
            segments=segments,
        )


class YouTubeProcessor:
    """
    Online route is deliberately restrained:
    - no title pre-flight request before captions;
    - retry only once after a delay;
    - batch-level delay is handled in app.py.
    Local media/transcript overrides avoid YouTube requests entirely.
    """

    def __init__(self, download_directory: str | Path) -> None:
        self.download_directory = Path(download_directory)
        self.download_directory.mkdir(parents=True, exist_ok=True)

    def process_job(
        self,
        job: VideoJob,
        mode: str,
        caption_languages: list[str],
        whisper_model: str,
        whisper_language: str | None,
        retry_delay_seconds: float,
    ) -> TranscriptDocument:
        ref = parse_youtube_reference(job.url)
        title_override = job.title or ref.video_id

        if job.transcript_file:
            return self._from_local_transcript(job, ref)

        if job.media_file:
            document = WhisperMediaTranscriber(whisper_model).transcribe(
                media_path=job.media_file,
                source_url=ref.normalized_url,
                video_id=ref.video_id,
                title=title_override,
                language=whisper_language,
                source_type="local_media_whisper",
            )
            return _trim_to_link_start(document, ref.start_seconds)

        return self._process_online(
            ref=ref,
            title_override=job.title,
            mode=mode,
            caption_languages=caption_languages,
            whisper_model=whisper_model,
            whisper_language=whisper_language,
            retry_delay_seconds=retry_delay_seconds,
        )

    def _process_online(
        self,
        ref: YouTubeReference,
        title_override: str | None,
        mode: str,
        caption_languages: list[str],
        whisper_model: str,
        whisper_language: str | None,
        retry_delay_seconds: float,
    ) -> TranscriptDocument:
        caption_failure: Exception | None = None

        if mode != "Audio transcription only":
            for attempt in range(2):
                try:
                    document = self._captions_document(
                        ref.normalized_url,
                        ref.video_id,
                        title_override,
                        caption_languages,
                    )
                    return _trim_to_link_start(document, ref.start_seconds)
                except Exception as error:
                    caption_failure = error
                    if attempt == 0 and self._looks_like_temporary_block(error):
                        time.sleep(max(1.0, retry_delay_seconds))
                        continue
                    break

            if mode == "Captions only":
                self._raise_caption_failure(caption_failure)

        if mode in {"Captions first, audio fallback", "Audio transcription only"}:
            try:
                audio_path, downloaded_title = self._download_audio(
                    ref.normalized_url,
                    ref.video_id,
                )
                document = WhisperMediaTranscriber(whisper_model).transcribe(
                    media_path=audio_path,
                    source_url=ref.normalized_url,
                    video_id=ref.video_id,
                    title=title_override or downloaded_title or ref.video_id,
                    language=whisper_language,
                    source_type="downloaded_audio_whisper",
                )
                return _trim_to_link_start(document, ref.start_seconds)
            except Exception as audio_error:
                if caption_failure and self._looks_like_temporary_block(caption_failure):
                    raise OnlineAccessBlockedError(
                        "YouTube blocked automated caption requests from this connection, "
                        "and audio retrieval was also refused. To complete this video now, "
                        "add a MEDIA_FILE or TRANSCRIPT_FILE line to its input block and rerun."
                    ) from audio_error
                raise YouTubeProcessingError(
                    "The video could not be processed online. "
                    f"Caption detail: {caption_failure}. Audio detail: {audio_error}"
                ) from audio_error

        raise YouTubeProcessingError("Unrecognized processing mode.")

    @staticmethod
    def _looks_like_temporary_block(error: Exception) -> bool:
        message = str(error).lower()
        return (
            "blocking requests from your ip" in message
            or "requestblocked" in message
            or "ipblocked" in message
            or "too many requests" in message
        )

    def _raise_caption_failure(self, failure: Exception | None) -> None:
        if failure and self._looks_like_temporary_block(failure):
            raise OnlineAccessBlockedError(
                "YouTube blocked automated caption requests from this connection. "
                "Wait before retrying, or add a local MEDIA_FILE/TRANSCRIPT_FILE source."
            ) from failure
        raise YouTubeProcessingError(
            f"No usable caption track could be retrieved. Detail: {failure}"
        ) from failure

    def _captions_document(
        self,
        normalized_url: str,
        video_id: str,
        title_override: str | None,
        preferred_languages: list[str],
    ) -> TranscriptDocument:
        languages = preferred_languages or ["en"]
        transcript_list = YouTubeTranscriptApi().list(video_id)
        track = transcript_list.find_transcript(languages)
        fetched = track.fetch()

        segments = [
            TranscriptSegment(
                start=float(snippet.start),
                end=float(snippet.start + snippet.duration),
                text=clean_text(snippet.text),
            )
            for snippet in fetched.snippets
            if clean_text(snippet.text)
        ]
        if not segments:
            raise YouTubeProcessingError("The selected caption track was empty.")

        # Title retrieval is delayed until after captions succeed; if metadata retrieval
        # fails, the supplied TITLE value (or video ID) keeps the batch usable.
        title = title_override or self._get_title_best_effort(normalized_url, video_id)
        return TranscriptDocument(
            source_url=normalized_url,
            video_id=video_id,
            video_title=title,
            source_type="youtube_auto_captions" if track.is_generated else "youtube_captions",
            language=track.language_code,
            language_probability=1.0,
            transcription_model="YouTube caption track",
            duration_seconds=segments[-1].end,
            text=" ".join(segment.text for segment in segments),
            segments=segments,
        )

    def _download_audio(self, url: str, video_id: str) -> tuple[Path, str]:
        options = {
            "format": "bestaudio/best",
            "outtmpl": str(self.download_directory / "%(id)s.%(ext)s"),
            "noplaylist": True,
            "quiet": True,
            "no_warnings": True,
            "restrictfilenames": True,
        }
        try:
            with YoutubeDL(options) as downloader:
                info = downloader.extract_info(url, download=True)
                title = str(info.get("title") or video_id)
                prepared = Path(downloader.prepare_filename(info))
        except DownloadError as error:
            raise YouTubeProcessingError(str(error)) from error

        if prepared.exists():
            return prepared, title
        candidates = sorted(
            self.download_directory.glob(f"{video_id}.*"),
            key=lambda path: path.stat().st_mtime,
            reverse=True,
        )
        if not candidates:
            raise YouTubeProcessingError("Audio download did not produce a file.")
        return candidates[0], title

    @staticmethod
    def _get_title_best_effort(url: str, fallback: str) -> str:
        try:
            with YoutubeDL(
                {
                    "skip_download": True,
                    "noplaylist": True,
                    "quiet": True,
                    "no_warnings": True,
                }
            ) as downloader:
                info = downloader.extract_info(url, download=False)
                return str(info.get("title") or fallback)
        except Exception:
            return fallback

    @staticmethod
    def _from_local_transcript(job: VideoJob, ref: YouTubeReference) -> TranscriptDocument:
        path = Path(job.transcript_file or "")
        if not path.exists():
            raise FileNotFoundError(f"Local transcript file was not found: {path}")
        text = path.read_text(encoding="utf-8").strip()
        if not text:
            raise ValueError(f"Local transcript file is empty: {path}")

        # Plain copied transcripts usually do not have machine-readable timestamps.
        segment = TranscriptSegment(start=ref.start_seconds, end=ref.start_seconds, text=text)
        return TranscriptDocument(
            source_url=ref.normalized_url,
            video_id=ref.video_id,
            video_title=job.title or path.stem,
            source_type="local_transcript_file",
            language="en",
            language_probability=1.0,
            transcription_model="Provided transcript text",
            duration_seconds=0.0,
            text=text,
            segments=[segment],
        )
