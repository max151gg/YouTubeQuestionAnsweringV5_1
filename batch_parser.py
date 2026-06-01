from __future__ import annotations

import re

from models import VideoJob


YOUTUBE_LINK_RE = re.compile(
    r"(https?://)?(www\.)?(m\.)?(youtube\.com/(watch\?[^ ]*v=|shorts/|live/|embed/)|youtu\.be/)"
    r"[A-Za-z0-9_-]{11}",
    flags=re.IGNORECASE,
)


class BatchFormatError(ValueError):
    pass


def _remove_prefix(line: str, prefixes: tuple[str, ...]) -> str:
    upper = line.upper()
    for prefix in prefixes:
        if upper.startswith(prefix):
            return line[len(prefix):].strip()
    return line.strip()


def looks_like_youtube_url(text: str) -> bool:
    return bool(YOUTUBE_LINK_RE.search(text.strip()))


def parse_batch_input(raw_text: str) -> list[VideoJob]:
    """
    Parse the original V5 input and the new offline-recovery fields.

    Standard online block:
        VIDEO: https://youtu.be/...
        Q: Question one?

    Recovery block when YouTube refuses automated access:
        VIDEO: https://youtu.be/...
        TITLE: Exact video title
        MEDIA_FILE: C:\\Users\\...\\video.mp4
        Q: Question one?

    Alternatively, provide a copied transcript:
        TRANSCRIPT_FILE: C:\\Users\\...\\video_transcript.txt
    """
    jobs: list[VideoJob] = []
    active_url: str | None = None
    active_title: str | None = None
    active_media_file: str | None = None
    active_transcript_file: str | None = None
    active_questions: list[str] = []

    def close_active_job() -> None:
        nonlocal active_url, active_title, active_media_file, active_transcript_file, active_questions
        if active_url is None:
            return
        if not active_questions:
            raise BatchFormatError(
                f"No questions were supplied for the video link:\n{active_url}"
            )
        if active_media_file and active_transcript_file:
            raise BatchFormatError(
                f"A video block cannot contain both MEDIA_FILE and TRANSCRIPT_FILE:\n{active_url}"
            )
        jobs.append(
            VideoJob(
                url=active_url,
                title=active_title,
                media_file=active_media_file,
                transcript_file=active_transcript_file,
                questions=active_questions.copy(),
            )
        )
        active_url = None
        active_title = None
        active_media_file = None
        active_transcript_file = None
        active_questions = []

    for line_number, original_line in enumerate(raw_text.splitlines(), start=1):
        line = original_line.strip()
        if not line or line in {"---", "===", "-----"}:
            continue
        if line.startswith("#"):
            continue

        possible_video = _remove_prefix(line, ("VIDEO:", "URL:", "LINK:"))
        is_labelled_video = any(
            line.upper().startswith(prefix) for prefix in ("VIDEO:", "URL:", "LINK:")
        )
        if is_labelled_video or looks_like_youtube_url(line):
            if not looks_like_youtube_url(possible_video):
                raise BatchFormatError(
                    f"Line {line_number} begins a video block but does not contain a valid "
                    "YouTube watch/short/live/youtu.be link."
                )
            close_active_job()
            active_url = possible_video
            continue

        if active_url is None:
            raise BatchFormatError(
                f"Line {line_number} contains information before any YouTube link:\n{line}"
            )

        upper = line.upper()
        if upper.startswith("TITLE:"):
            active_title = line[len("TITLE:"):].strip() or None
            continue
        if upper.startswith("MEDIA_FILE:") or upper.startswith("LOCAL_FILE:"):
            prefix = "MEDIA_FILE:" if upper.startswith("MEDIA_FILE:") else "LOCAL_FILE:"
            active_media_file = line[len(prefix):].strip() or None
            continue
        if upper.startswith("TRANSCRIPT_FILE:"):
            active_transcript_file = line[len("TRANSCRIPT_FILE:"):].strip() or None
            continue

        question = _remove_prefix(line, ("QUESTION:", "Q:"))
        if question:
            active_questions.append(question)

    close_active_job()
    if not jobs:
        raise BatchFormatError("No YouTube video blocks were found.")
    return jobs


def format_jobs_preview(jobs: list[VideoJob]) -> str:
    lines: list[str] = []
    for index, job in enumerate(jobs, start=1):
        lines.append(f"VIDEO {index}: {job.url}")
        if job.title:
            lines.append(f"  Title override: {job.title}")
        if job.media_file:
            lines.append(f"  Recovery source: local media — {job.media_file}")
        elif job.transcript_file:
            lines.append(f"  Recovery source: local transcript — {job.transcript_file}")
        else:
            lines.append("  Source: automatic YouTube processing")
        for question_index, question in enumerate(job.questions, start=1):
            lines.append(f"  Question {question_index}: {question}")
        lines.append("")
    return "\n".join(lines).rstrip()
