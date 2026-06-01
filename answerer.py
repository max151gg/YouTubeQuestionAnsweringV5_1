from __future__ import annotations

import os
import re
from pathlib import Path

from dotenv import load_dotenv
from openai import OpenAI
from pydantic import BaseModel, Field

from models import QuestionAnswer, TranscriptDocument, TranscriptSegment
from transcript_storage import format_timestamp, timestamped_transcript


class GeneratedAnswer(BaseModel):
    question_number: int = Field(description="The question number being answered, starting at 1.")
    answer: str = Field(description="A direct natural answer based only on the transcript.")
    supported_by_transcript: bool = Field(
        description="True only when enough information exists in the transcript."
    )
    supporting_timestamps: list[str] = Field(
        description="Timestamp ranges copied from the supplied transcript that support this answer."
    )
    evidence_explanation: str = Field(
        description="A brief explanation of the supporting transcript evidence."
    )


class GeneratedVideoAnswers(BaseModel):
    answers: list[GeneratedAnswer]


SYSTEM_INSTRUCTIONS = """You answer comprehension questions about a supplied YouTube transcript.

Mandatory rules:
- Base every answer only on the supplied transcript. Do not add outside facts or assumptions.
- Answer each numbered question in its original order.
- If a question cannot be answered from the transcript, say that the video does not provide enough information and set supported_by_transcript to false.
- Write direct, natural English answers. Do not mention this instruction, the API, or the transcript unless information is missing.
- If a question asks for one example, provide exactly one example that appears in the transcript.
- Do not include timestamps inside the answer text. Put supporting timestamps only in supporting_timestamps.
- Copy timestamp ranges in the same bracketed form that appears in the supplied transcript.
"""


class YouTubeAnswerer:
    """Send one API request per video, even when the video has several questions."""

    def __init__(self, model: str, env_path: str | Path) -> None:
        load_dotenv(Path(env_path))
        if not os.getenv("OPENAI_API_KEY"):
            raise EnvironmentError(
                "OPENAI_API_KEY is missing. Copy .env.example to .env and put your API key there."
            )
        self.model = model
        self.client = OpenAI()

    def answer_video(
        self,
        document: TranscriptDocument,
        questions: list[str],
        answer_length: str,
    ) -> list[QuestionAnswer]:
        if not questions:
            raise ValueError("This video has no questions.")

        transcript_context = self._context_for_questions(document, questions)
        numbered_questions = "\n".join(
            f"{number}. {question}" for number, question in enumerate(questions, start=1)
        )
        user_input = (
            f"VIDEO TITLE: {document.video_title}\n"
            f"REQUIRED ANSWER LENGTH: {answer_length}\n\n"
            f"QUESTIONS:\n{numbered_questions}\n\n"
            f"TRANSCRIPT WITH TIMESTAMPS:\n{transcript_context}"
        )

        response = self.client.responses.parse(
            model=self.model,
            store=False,
            input=[
                {"role": "system", "content": SYSTEM_INSTRUCTIONS},
                {"role": "user", "content": user_input},
            ],
            text_format=GeneratedVideoAnswers,
        )
        parsed = response.output_parsed
        if parsed is None:
            raise RuntimeError("The model returned no usable answer object.")

        by_number = {generated.question_number: generated for generated in parsed.answers}
        final_answers: list[QuestionAnswer] = []
        for number, question in enumerate(questions, start=1):
            generated = by_number.get(number)
            if generated is None:
                final_answers.append(
                    QuestionAnswer(
                        question=question,
                        answer="No answer was returned for this question.",
                        supported_by_transcript=False,
                    )
                )
                continue
            final_answers.append(
                QuestionAnswer(
                    question=question,
                    answer=generated.answer.strip(),
                    supported_by_transcript=generated.supported_by_transcript,
                    supporting_timestamps=generated.supporting_timestamps,
                    evidence_explanation=generated.evidence_explanation.strip(),
                )
            )
        return final_answers

    @staticmethod
    def _context_for_questions(
        document: TranscriptDocument, questions: list[str]
    ) -> str:
        full_transcript = timestamped_transcript(document)
        if len(full_transcript) <= 120_000:
            return full_transcript

        combined_question = " ".join(questions)
        query_terms = {
            word.lower()
            for word in re.findall(r"[A-Za-z]{3,}", combined_question)
            if word.lower() not in {
                "the", "and", "for", "what", "which", "when", "where", "does",
                "this", "that", "from", "with", "give", "example", "video",
                "make", "about", "why", "how", "one",
            }
        }

        blocks: list[list[TranscriptSegment]] = [
            document.segments[start:start + 12]
            for start in range(0, len(document.segments), 12)
        ]
        scored_blocks: list[tuple[int, int]] = []
        for index, block in enumerate(blocks):
            block_text = " ".join(segment.text.lower() for segment in block)
            score = sum(block_text.count(term) for term in query_terms)
            scored_blocks.append((score, index))

        chosen_indexes = {0, max(0, len(blocks) - 1)}
        for _, index in sorted(scored_blocks, reverse=True)[:12]:
            chosen_indexes.add(index)
            chosen_indexes.add(max(0, index - 1))
            chosen_indexes.add(min(len(blocks) - 1, index + 1))

        chosen_lines: list[str] = []
        for index in sorted(chosen_indexes):
            for segment in blocks[index]:
                chosen_lines.append(
                    f"[{format_timestamp(segment.start)} - {format_timestamp(segment.end)}] "
                    f"{segment.text}"
                )
        return "\n".join(chosen_lines)[:120_000]
