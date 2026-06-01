# YouTube Multi-Video Answer Collector — Version 5.1 Reliability Fix

This update fixes the failure mode where a batch processes a few YouTube videos and then reports that automated transcript requests have been blocked.

## What caused your failure

Your previous run did not fail because Whisper could not understand the videos. It failed earlier, during access to the YouTube content:

- `youtube-transcript-api` reported that YouTube blocked automated requests from your connection.
- The audio fallback then failed because `yt-dlp` was also refused access to the same video page.
- Continuing to send more automated requests after that point produces repeated failures.

Version 5.1 avoids making this worse and gives you a completion route that does not depend on the blocked automated request.

## What Version 5.1 changes

1. **Request throttling**  
   Online video jobs wait between requests. Default: 8 seconds.

2. **A single delayed retry for temporary caption failure**  
   The program retries once after the configured delay instead of immediately hammering the endpoint.

3. **Online block circuit breaker**  
   When YouTube blocks one automatic job and its online audio fallback also fails, the app stops repeatedly trying the same blocked route for every remaining online-only job.

4. **Local media recovery**  
   Add a local audio/video file to any video block:
   ```text
   VIDEO: https://www.youtube.com/watch?v=sQuM5e0QGLg
   TITLE: We Are All Different - and THAT'S AWESOME!
   MEDIA_FILE: C:\Users\YourName\Downloads\sQuM5e0QGLg.mp4
   Q: ...
   ```
   The app transcribes that file locally with `faster-whisper`, answers all associated questions, and includes it in the same final combined report.

5. **Local transcript recovery**  
   If you already have text from a video's transcript, add:
   ```text
   TRANSCRIPT_FILE: C:\Users\YourName\Downloads\sQuM5e0QGLg_transcript.txt
   ```
   The program skips YouTube retrieval and uses the supplied text to answer the questions.

6. **Timestamp-aware YouTube links**  
   Links containing `?t=248`, `&t=347s`, etc. now trim retrieved full-video transcripts to begin at the linked point. This is useful for the News/Kids Edition links in your question sheet.

7. **Fewer unnecessary online requests**  
   The program no longer attempts to retrieve a YouTube title before it knows it has obtained transcript content.

## Installation

Open the extracted project in PyCharm and run:

```bash
python -m pip install -r requirements.txt
```

Copy your Version 5 `.env` file into this project folder, or copy `.env.example` to `.env` and add your OpenAI key:

```env
OPENAI_API_KEY="your_actual_openai_api_key_here"
```

Run:

```text
app.py
```

## Your quickest route now

### First attempt
Paste the original `part c 2.txt` file into Version 5.1 and keep:

```text
Delay between online videos: 8
Method: Captions first, audio fallback
Reuse saved transcripts: checked
```

Already completed/saved transcripts can be reused.

### If an online-block message appears again
For each failed video, provide either `MEDIA_FILE:` or `TRANSCRIPT_FILE:` beneath its `VIDEO:` line and rerun the batch. The app will process those items locally and still create the single combined output report.

Use the buttons **Insert Media Path** or **Insert Transcript Path** to avoid typing Windows file paths manually.

## Final report output

The requested combined report remains:

```text
outputs/ALL_VIDEO_ANSWERS_YYYY-MM-DD_HH-MM-SS.txt
```

It contains:

```text
VIDEO 1: Video title

Question 1: ...
Answer: ...

Question 2: ...
Answer: ...

VIDEO 2: Video title
...
```

## Files

```text
YouTubeQuestionAnsweringV5_1_ReliabilityFix/
├── app.py
├── models.py
├── batch_parser.py
├── youtube_processor.py
├── transcript_storage.py
├── answerer.py
├── report_writer.py
├── requirements.txt
├── .env.example
├── recovery_input_template.txt
├── outputs/
├── downloads/
├── manual_media/
└── manual_transcripts/
```
