from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

from models import TranscriptDocument, TranscriptSegment


def format_timestamp(seconds: float) -> str:
    seconds_total = max(0, int(round(seconds)))
    hours, remaining = divmod(seconds_total, 3600)
    minutes, seconds_part = divmod(remaining, 60)
    return f"{hours:02}:{minutes:02}:{seconds_part:02}"


def timestamped_transcript(document: TranscriptDocument) -> str:
    return "\n".join(
        f"[{format_timestamp(segment.start)} - {format_timestamp(segment.end)}] {segment.text}"
        for segment in document.segments
    )


def transcript_json_path(output_root: str | Path, video_id: str) -> Path:
    return Path(output_root) / video_id / f"{video_id}_segments.json"


def save_transcript(document: TranscriptDocument, output_root: str | Path) -> dict[str, Path]:
    folder = Path(output_root) / document.video_id
    folder.mkdir(parents=True, exist_ok=True)

    plain_path = folder / f"{document.video_id}_transcript.txt"
    timestamped_path = folder / f"{document.video_id}_timestamped.txt"
    json_path = folder / f"{document.video_id}_segments.json"

    plain_path.write_text(document.text + "\n", encoding="utf-8")
    timestamped_path.write_text(
        (
            f"Video title: {document.video_title}\n"
            f"Video URL: {document.source_url}\n"
            f"Transcript source: {document.source_type}\n"
            f"Language: {document.language}\n"
            f"Transcription model: {document.transcription_model}\n\n"
            f"{timestamped_transcript(document)}\n"
        ),
        encoding="utf-8",
    )
    json_path.write_text(
        json.dumps(asdict(document), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return {"plain": plain_path, "timestamped": timestamped_path, "json": json_path}


def load_transcript(json_path: str | Path) -> TranscriptDocument:
    payload = json.loads(Path(json_path).read_text(encoding="utf-8"))
    return TranscriptDocument(
        source_url=payload["source_url"],
        video_id=payload["video_id"],
        video_title=payload.get("video_title", payload["video_id"]),
        source_type=payload.get("source_type", "saved_transcript"),
        language=payload.get("language", "unknown"),
        language_probability=float(payload.get("language_probability", 0.0)),
        transcription_model=payload.get("transcription_model", "unknown"),
        duration_seconds=float(payload.get("duration_seconds", 0.0)),
        text=payload.get("text", ""),
        segments=[
            TranscriptSegment(
                start=float(segment["start"]),
                end=float(segment["end"]),
                text=segment["text"],
            )
            for segment in payload.get("segments", [])
        ],
    )
