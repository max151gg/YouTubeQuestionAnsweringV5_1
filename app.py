from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText

from answerer import YouTubeAnswerer
from batch_parser import BatchFormatError, format_jobs_preview, parse_batch_input
from models import CompletedVideo, FailedVideo, VideoJob
from report_writer import write_batch_report
from transcript_storage import load_transcript, save_transcript, transcript_json_path
from youtube_processor import OnlineAccessBlockedError, YouTubeProcessor, extract_youtube_video_id


BASE_DIR = Path(__file__).resolve().parent
OUTPUT_DIR = BASE_DIR / "outputs"
DOWNLOAD_DIR = BASE_DIR / "downloads"

EXAMPLE_BATCH = """# Standard online video block:
VIDEO: https://www.youtube.com/watch?v=abcdefghijk
Q: What is the main idea of this clip?
Q: Give one example from the clip and explain.

# If YouTube blocks automatic retrieval, use a local recovery source:
VIDEO: https://www.youtube.com/watch?v=lmnopqrstuv&t=44s
TITLE: Title shown on YouTube
MEDIA_FILE: C:\\Users\\YourName\\Downloads\\lmnopqrstuv.mp4
Q: What is the main idea of this clip?
"""


class BatchYouTubeAnswerApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("YouTube Multi-Video Answer Collector — Version 5.1 Reliability Fix")
        self.geometry("1280x900")
        self.minsize(1070, 740)

        self.processing_mode = tk.StringVar(value="Captions first, audio fallback")
        self.caption_languages = tk.StringVar(value="en")
        self.whisper_model = tk.StringVar(value="small")
        self.whisper_language = tk.StringVar(value="en")
        self.answer_model = tk.StringVar(value="gpt-5.4-mini")
        self.answer_length = tk.StringVar(value="Short answer: 2-4 complete sentences")
        self.reuse_transcripts = tk.BooleanVar(value=True)
        self.delay_seconds = tk.StringVar(value="8")
        self.status = tk.StringVar(
            value="Paste video links and questions. Use MEDIA_FILE/TRANSCRIPT_FILE for blocked videos."
        )
        self.progress = tk.DoubleVar(value=0.0)
        self._build_ui()

    def _build_ui(self) -> None:
        shell = ttk.Frame(self, padding=14)
        shell.pack(fill=tk.BOTH, expand=True)

        ttk.Label(
            shell,
            text="YouTube Multi-Video Answer Collector — Reliability Fix",
            font=("Segoe UI", 20, "bold"),
        ).pack(anchor=tk.W)
        ttk.Label(
            shell,
            text=(
                "Batch answers with throttled online retrieval and local recovery sources "
                "when YouTube refuses automated transcript/audio access."
            ),
        ).pack(anchor=tk.W, pady=(3, 12))

        settings = ttk.LabelFrame(shell, text="Processing settings", padding=10)
        settings.pack(fill=tk.X)
        ttk.Label(settings, text="Method:").grid(row=0, column=0, sticky=tk.W)
        ttk.Combobox(
            settings,
            textvariable=self.processing_mode,
            state="readonly",
            width=29,
            values=(
                "Captions first, audio fallback",
                "Captions only",
                "Audio transcription only",
            ),
        ).grid(row=0, column=1, sticky=tk.W, padx=(7, 25))
        ttk.Label(settings, text="Caption languages:").grid(row=0, column=2, sticky=tk.W)
        ttk.Entry(settings, textvariable=self.caption_languages, width=12).grid(
            row=0, column=3, sticky=tk.W, padx=(7, 25)
        )
        ttk.Label(settings, text="Whisper model:").grid(row=0, column=4, sticky=tk.W)
        ttk.Combobox(
            settings,
            textvariable=self.whisper_model,
            state="readonly",
            width=12,
            values=("tiny", "base", "small", "medium", "large-v3"),
        ).grid(row=0, column=5, sticky=tk.W, padx=(7, 25))
        ttk.Label(settings, text="Audio language:").grid(row=0, column=6, sticky=tk.W)
        ttk.Entry(settings, textvariable=self.whisper_language, width=10).grid(
            row=0, column=7, sticky=tk.W, padx=(7, 0)
        )

        ttk.Label(settings, text="Answer model:").grid(row=1, column=0, sticky=tk.W, pady=(10, 0))
        ttk.Combobox(
            settings,
            textvariable=self.answer_model,
            state="readonly",
            width=20,
            values=("gpt-5.4-mini", "gpt-5.5"),
        ).grid(row=1, column=1, sticky=tk.W, padx=(7, 25), pady=(10, 0))
        ttk.Label(settings, text="Answer length:").grid(row=1, column=2, sticky=tk.W, pady=(10, 0))
        ttk.Combobox(
            settings,
            textvariable=self.answer_length,
            state="readonly",
            width=39,
            values=(
                "Short answer: 2-4 complete sentences",
                "Developed answer: 4-6 complete sentences",
            ),
        ).grid(row=1, column=3, columnspan=3, sticky=tk.W, padx=(7, 25), pady=(10, 0))
        ttk.Label(settings, text="Delay between online videos:").grid(
            row=1, column=6, sticky=tk.W, pady=(10, 0)
        )
        ttk.Entry(settings, textvariable=self.delay_seconds, width=6).grid(
            row=1, column=7, sticky=tk.W, padx=(7, 0), pady=(10, 0)
        )

        ttk.Checkbutton(
            settings,
            text="Reuse saved transcripts when available",
            variable=self.reuse_transcripts,
        ).grid(row=2, column=0, columnspan=3, sticky=tk.W, pady=(10, 0))
        ttk.Label(
            settings,
            text="Recommended: keep the delay at 8 seconds for large batches.",
        ).grid(row=2, column=3, columnspan=5, sticky=tk.W, pady=(10, 0))

        panes = ttk.Panedwindow(shell, orient=tk.HORIZONTAL)
        panes.pack(fill=tk.BOTH, expand=True, pady=(12, 0))
        input_frame = ttk.LabelFrame(panes, text="Batch input", padding=8)
        output_frame = ttk.LabelFrame(panes, text="Preview / Results", padding=8)
        panes.add(input_frame, weight=1)
        panes.add(output_frame, weight=1)

        ttk.Label(
            input_frame,
            text="Use VIDEO + Q normally. For blocked videos add TITLE + MEDIA_FILE or TRANSCRIPT_FILE.",
        ).pack(anchor=tk.W, pady=(0, 5))
        self.batch_input = ScrolledText(input_frame, wrap=tk.WORD, font=("Consolas", 10))
        self.batch_input.pack(fill=tk.BOTH, expand=True)
        self.batch_input.insert("1.0", EXAMPLE_BATCH)

        input_actions = ttk.Frame(input_frame)
        input_actions.pack(fill=tk.X, pady=(8, 0))
        ttk.Button(input_actions, text="Load Batch TXT", command=self.load_batch_txt).pack(side=tk.LEFT)
        ttk.Button(input_actions, text="Insert Media Path", command=self.insert_media_path).pack(
            side=tk.LEFT, padx=(8, 0)
        )
        ttk.Button(input_actions, text="Insert Transcript Path", command=self.insert_transcript_path).pack(
            side=tk.LEFT, padx=(8, 0)
        )
        ttk.Button(input_actions, text="Clear", command=self.clear_input).pack(side=tk.LEFT, padx=(8, 0))

        self.tabs = ttk.Notebook(output_frame)
        self.tabs.pack(fill=tk.BOTH, expand=True)
        self.preview_box = self._tab("Parsed Jobs")
        self.results_box = self._tab("Answers")
        self.log_box = self._tab("Processing Log")
        ttk.Button(output_frame, text="Open Output Folder", command=self.open_output_folder).pack(
            anchor=tk.E, pady=(8, 0)
        )

        actions = ttk.Frame(shell)
        actions.pack(fill=tk.X, pady=(10, 0))
        self.validate_button = ttk.Button(actions, text="Validate Batch Input", command=self.validate_batch)
        self.validate_button.pack(side=tk.LEFT)
        self.process_button = ttk.Button(actions, text="Process All Videos", command=self.begin_batch)
        self.process_button.pack(side=tk.LEFT, padx=(8, 0))
        ttk.Label(actions, textvariable=self.status, font=("Segoe UI", 10, "italic")).pack(
            side=tk.LEFT, padx=(18, 0)
        )
        ttk.Progressbar(shell, variable=self.progress, maximum=100).pack(fill=tk.X, pady=(8, 0))

    def _tab(self, name: str) -> ScrolledText:
        frame = ttk.Frame(self.tabs, padding=6)
        self.tabs.add(frame, text=name)
        box = ScrolledText(frame, wrap=tk.WORD, font=("Segoe UI", 10))
        box.pack(fill=tk.BOTH, expand=True)
        return box

    def _parse_or_alert(self) -> list[VideoJob] | None:
        try:
            return parse_batch_input(self.batch_input.get("1.0", tk.END))
        except BatchFormatError as error:
            messagebox.showerror("Batch format error", str(error))
            self.status.set("Batch input format is invalid.")
            return None

    def validate_batch(self) -> None:
        jobs = self._parse_or_alert()
        if jobs is None:
            return
        total_questions = sum(len(job.questions) for job in jobs)
        local_count = sum(1 for job in jobs if job.media_file or job.transcript_file)
        self.preview_box.delete("1.0", tk.END)
        self.preview_box.insert(tk.END, format_jobs_preview(jobs))
        self.tabs.select(0)
        self.status.set(
            f"Valid batch: {len(jobs)} video(s), {total_questions} question(s), "
            f"{local_count} local recovery source(s)."
        )

    def begin_batch(self) -> None:
        jobs = self._parse_or_alert()
        if jobs is None:
            return
        try:
            delay = float(self.delay_seconds.get())
            if delay < 0:
                raise ValueError
        except ValueError:
            messagebox.showerror("Invalid delay", "Delay must be a non-negative number of seconds.")
            return

        self.preview_box.delete("1.0", tk.END)
        self.preview_box.insert(tk.END, format_jobs_preview(jobs))
        self.results_box.delete("1.0", tk.END)
        self.log_box.delete("1.0", tk.END)
        self.tabs.select(2)
        self._set_busy(True)
        self.progress.set(0)
        self.status.set(f"Starting batch of {len(jobs)} video(s)...")
        threading.Thread(target=self._batch_worker, args=(jobs, delay), daemon=True).start()

    def _batch_worker(self, jobs: list[VideoJob], delay: float) -> None:
        completed: list[CompletedVideo] = []
        failed: list[FailedVideo] = []
        processor = YouTubeProcessor(DOWNLOAD_DIR)
        online_access_blocked = False

        try:
            answerer = YouTubeAnswerer(
                model=self.answer_model.get(),
                env_path=BASE_DIR / ".env",
            )
        except Exception as error:
            self.after(0, lambda: self._finish_with_error("API setup failed", str(error)))
            return

        for index, job in enumerate(jobs, start=1):
            has_local_source = bool(job.media_file or job.transcript_file)
            self.after(
                0,
                lambda i=index, u=job.url: self._append_log(
                    f"[{i}/{len(jobs)}] Processing: {u}\n"
                ),
            )

            try:
                video_id = extract_youtube_video_id(job.url)
                saved_path = transcript_json_path(OUTPUT_DIR, video_id)

                if self.reuse_transcripts.get() and saved_path.exists() and not has_local_source:
                    document = load_transcript(saved_path)
                    self.after(0, lambda t=document.video_title: self._append_log(
                        f"  Reused saved transcript: {t}\n"
                    ))
                elif online_access_blocked and not has_local_source:
                    raise OnlineAccessBlockedError(
                        "Skipped online retrieval because YouTube already blocked automated "
                        "requests earlier in this run. Add MEDIA_FILE or TRANSCRIPT_FILE for this video."
                    )
                else:
                    languages = [
                        item.strip() for item in self.caption_languages.get().split(",") if item.strip()
                    ]
                    document = processor.process_job(
                        job=job,
                        mode=self.processing_mode.get(),
                        caption_languages=languages,
                        whisper_model=self.whisper_model.get(),
                        whisper_language=self.whisper_language.get().strip() or None,
                        retry_delay_seconds=delay,
                    )
                    save_transcript(document, OUTPUT_DIR)
                    self.after(
                        0,
                        lambda t=document.video_title, s=document.source_type: self._append_log(
                            f"  Transcript ready: {t} ({s})\n"
                        ),
                    )

                answers = answerer.answer_video(
                    document=document,
                    questions=job.questions,
                    answer_length=self.answer_length.get(),
                )
                completed.append(CompletedVideo(document=document, answers=answers))
                self.after(
                    0,
                    lambda t=document.video_title, n=len(answers): self._append_log(
                        f"  Answered {n} question(s): {t}\n\n"
                    ),
                )
            except OnlineAccessBlockedError as error:
                online_access_blocked = True
                failed.append(FailedVideo(url=job.url, questions=job.questions, error_message=str(error)))
                self.after(0, lambda e=str(error): self._append_log(f"  ONLINE BLOCK: {e}\n\n"))
            except Exception as error:
                failed.append(FailedVideo(url=job.url, questions=job.questions, error_message=str(error)))
                self.after(0, lambda e=str(error): self._append_log(f"  FAILED: {e}\n\n"))

            self.after(0, lambda p=index / len(jobs) * 100: self.progress.set(p))
            if index < len(jobs) and not has_local_source and not online_access_blocked:
                self.after(0, lambda d=delay: self._append_log(f"  Waiting {d:g}s before next online video...\n\n"))
                time.sleep(delay)

        report_paths = write_batch_report(completed, failed, OUTPUT_DIR)
        self.after(0, lambda: self._display_completed_batch(completed, failed, report_paths))

    def _display_completed_batch(self, completed, failed, paths) -> None:
        self._set_busy(False)
        self.results_box.delete("1.0", tk.END)
        for video_number, result in enumerate(completed, start=1):
            self.results_box.insert(
                tk.END, f"VIDEO {video_number}: {result.document.video_title}\n" + "=" * 75 + "\n\n"
            )
            for question_number, answer in enumerate(result.answers, start=1):
                self.results_box.insert(
                    tk.END, f"Question {question_number}: {answer.question}\nAnswer: {answer.answer}\n\n"
                )
            self.results_box.insert(tk.END, "\n")

        if failed:
            self.results_box.insert(tk.END, "VIDEOS REQUIRING A LOCAL RECOVERY SOURCE\n" + "=" * 75 + "\n")
            for failed_job in failed:
                self.results_box.insert(
                    tk.END, f"{failed_job.url}\n{failed_job.error_message}\n\n"
                )

        self.results_box.insert(
            tk.END,
            "\nCOMBINED TEXT FILE SAVED HERE:\n"
            f"{paths['clean_report']}\n\nEvidence report:\n{paths['evidence_report']}\n\n"
            f"JSON report:\n{paths['json_report']}\n",
        )
        self.tabs.select(1)
        self.status.set(
            f"Finished: {len(completed)} video(s) answered, {len(failed)} need recovery input."
        )
        messagebox.showinfo(
            "Batch complete",
            f"Combined answers saved here:\n\n{paths['clean_report']}\n\n"
            "For any blocked video, add MEDIA_FILE or TRANSCRIPT_FILE and rerun.",
        )

    def insert_media_path(self) -> None:
        path = filedialog.askopenfilename(
            title="Select a local audio or video file",
            filetypes=[
                ("Media", "*.mp3 *.wav *.m4a *.flac *.ogg *.aac *.mp4 *.mkv *.webm"),
                ("All files", "*.*"),
            ],
        )
        if path:
            self.batch_input.insert(tk.INSERT, f"MEDIA_FILE: {path}\n")

    def insert_transcript_path(self) -> None:
        path = filedialog.askopenfilename(
            title="Select a local transcript text file",
            filetypes=[("Text files", "*.txt"), ("All files", "*.*")],
        )
        if path:
            self.batch_input.insert(tk.INSERT, f"TRANSCRIPT_FILE: {path}\n")

    def load_batch_txt(self) -> None:
        path = filedialog.askopenfilename(
            title="Load a batch input text file",
            filetypes=[("Text files", "*.txt"), ("All files", "*.*")],
        )
        if path:
            self.batch_input.delete("1.0", tk.END)
            self.batch_input.insert("1.0", Path(path).read_text(encoding="utf-8"))
            self.status.set(f"Loaded batch input: {path}")

    def clear_input(self) -> None:
        self.batch_input.delete("1.0", tk.END)

    def _append_log(self, message: str) -> None:
        self.log_box.insert(tk.END, message)
        self.log_box.see(tk.END)

    def _set_busy(self, busy: bool) -> None:
        state = tk.DISABLED if busy else tk.NORMAL
        self.validate_button.configure(state=state)
        self.process_button.configure(state=state)

    def _finish_with_error(self, title: str, error: str) -> None:
        self._set_busy(False)
        self.status.set(title + ".")
        messagebox.showerror(title, error)

    @staticmethod
    def open_output_folder() -> None:
        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        if sys.platform.startswith("win"):
            os.startfile(OUTPUT_DIR)  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(OUTPUT_DIR)])
        else:
            subprocess.Popen(["xdg-open", str(OUTPUT_DIR)])


if __name__ == "__main__":
    BatchYouTubeAnswerApp().mainloop()
