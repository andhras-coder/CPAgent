# Milestone 1 manual media test

Start Docker Desktop with Linux containers. Run from the repository directory in PowerShell. Enter a random local owner key of at least 32 characters.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/download-media-models.ps1
$env:CP_OWNER_KEY = [System.Net.NetworkCredential]::new('', (Read-Host 'Local owner key' -AsSecureString)).Password
docker compose -p creatorpilot-media -f compose.yaml -f compose.media.yaml up --build -d --wait
```

Open [the offline media dashboard](http://127.0.0.1:8001) and sign in with the same key. It should show **Offline media processing and simulated YouTube actions**. The existing mock dashboard can run separately on port 8000.

Record three distinct H.264/AAC MP4s within the configured intake limits (512 MB, 900 seconds, 1920×1080 by default). Start with 30–45 seconds each. Record a clear, well-lit frame and leave a brief pause between ideas.

You can first try the generated clips in `.creatorpilot-media-fixtures` if that folder is present. Synthetic voices are useful for exercising the pipeline. Use your own recordings to judge caption accuracy.

| Clip | Example spoken material | Review |
| --- | --- | --- |
| English | “This lesson introduces arrays in Python.” Around 12 seconds, “Next, use an index to read an element.” Around 25 seconds, “Finally, use a loop to print the elements.” | English should follow the recording. Telugu should preserve the technical meaning. Check any chapter suggestions against the spoken transitions. |
| Telugu | “ఈ రోజు మనం కంప్యూటర్ గురించి నేర్చుకుందాం. ఇప్పుడు ఒక చిన్న ఉదాహరణ చూద్దాం.” | Telugu should preserve the original meaning and script. English should express the same meaning. |
| Mixed | “Today we will learn about Python arrays.” Pause. “ఇప్పుడు ఒక చిన్న ఉదాహరణ చూద్దాం.” Pause. “Use a loop to print the elements.” | Check both tracks for dropped phrases, wrong language, and changed technical terms around each switch. |

1. Select **English**, **Telugu**, or **Auto detect / mixed** for the matching clip. Upload it and wait for **Awaiting approval**. The timeline shows transcription and translation. The first Docker run can take a few minutes to load the model and process the clip.
2. Play the original in the review panel and open both SRT links before approval. Compare the text and cue times with the recording. Use **Edit captions** for corrections. If automatic captions are unavailable, use **Add captions** and paste a valid English and Telugu SRT.
3. Inspect the thumbnail. It should be a readable frame from the recording. Inspect the description for suggested chapters or the reason they were omitted.
4. Record any missed or mistranslated phrase so it can be reproduced. Choose private mock settings and approve the simulation, or cancel to clear the temporary preview. Repeat with the next clip.

The chapter heuristic requires two spoken transitions at least ten seconds apart and ten seconds remaining after the last transition. English and auto-detect use Faster-Whisper base. Selecting Telugu uses the Telugu-tuned CTranslate2 checkpoint when configured. Paar translates English text to Telugu. Whisper supplies a draft English translation for Telugu audio. Review both tracks before approving, especially for Telugu accents, code switching and programming terminology.

For troubleshooting or shutdown, use the same PowerShell session.

```powershell
docker compose -p creatorpilot-media -f compose.yaml -f compose.media.yaml logs --tail=50 api worker
docker compose -p creatorpilot-media -f compose.yaml -f compose.media.yaml down
```

- [Faster-Whisper base checkpoint and license](https://huggingface.co/Systran/faster-whisper-base)
- [Telugu checkpoint and Apache-2.0 attribution](https://huggingface.co/ukta-app/whisper-telugu-ct2)
- [Paar English-to-Telugu checkpoint and license](https://huggingface.co/udgamlabs/Paar-en-te)
