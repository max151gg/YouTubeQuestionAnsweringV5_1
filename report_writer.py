from __future__ import annotations

import json
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from models import CompletedVideo, FailedVideo


def write_batch_report(
    completed: list[CompletedVideo],
    failed: list[FailedVideo],
    output_root: str | Path,
) -> dict[str, Path]:
    """
    Create the user's clean combined TXT report:
        Video title
        Question
        Answer
        Question
        Answer
        ... then next video
    Also create JSON and an optional evidence TXT for debugging/trust.
    """
    root = Path(output_root)
    root.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")

    clean_report_path = root / f"ALL_VIDEO_ANSWERS_{timestamp}.txt"
    evidence_path = root / f"ALL_VIDEO_ANSWERS_WITH_EVIDENCE_{timestamp}.txt"
    json_path = root / f"ALL_VIDEO_ANSWERS_{timestamp}.json"

    clean_lines: list[str] = []
    evidence_lines: list[str] = []
    for video_number, result in enumerate(completed, start=1):
        heading = f"VIDEO {video_number}: {result.document.video_title}"
        divider = "=" * len(heading)

        clean_lines.extend([heading, divider, ""])
        evidence_lines.extend(
            [
                heading,
                divider,
                f"URL: {result.document.source_url}",
                f"Transcript source: {result.document.source_type}",
                "",
            ]
        )

        for question_number, answer in enumerate(result.answers, start=1):
            clean_lines.extend(
                [
                    f"Question {question_number}: {answer.question}",
                    f"Answer: {answer.answer}",
                    "",
                ]
            )
            supported = "Yes" if answer.supported_by_transcript else "No"
            timestamps = ", ".join(answer.supporting_timestamps) or "None"
            evidence_lines.extend(
                [
                    f"Question {question_number}: {answer.question}",
                    f"Answer: {answer.answer}",
                    f"Supported by transcript: {supported}",
                    f"Supporting timestamps: {timestamps}",
                    f"Evidence note: {answer.evidence_explanation}",
                    "",
                ]
            )
        clean_lines.append("")
        evidence_lines.append("")

    if failed:
        clean_lines.extend(["VIDEOS THAT COULD NOT BE PROCESSED", "=" * 34, ""])
        evidence_lines.extend(["VIDEOS THAT COULD NOT BE PROCESSED", "=" * 34, ""])
        for item in failed:
            clean_lines.extend([f"Video link: {item.url}", f"Error: {item.error_message}", ""])
            evidence_lines.extend([f"Video link: {item.url}", f"Error: {item.error_message}", ""])

    clean_report_path.write_text("\n".join(clean_lines).strip() + "\n", encoding="utf-8")
    evidence_path.write_text("\n".join(evidence_lines).strip() + "\n", encoding="utf-8")
    json_path.write_text(
        json.dumps(
            {
                "completed": [
                    {
                        "video_title": item.document.video_title,
                        "video_url": item.document.source_url,
                        "video_id": item.document.video_id,
                        "transcript_source": item.document.source_type,
                        "answers": [asdict(answer) for answer in item.answers],
                    }
                    for item in completed
                ],
                "failed": [asdict(item) for item in failed],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return {
        "clean_report": clean_report_path,
        "evidence_report": evidence_path,
        "json_report": json_path,
    }
