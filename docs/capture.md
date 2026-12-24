# Capture: how things get into the stack

**Capture** (the Android app in the `doc-scanner` repo) is the phone's way in. It captures things from the real world (scans today, conversations now, photos later), does what has to happen on the phone, and hands each one on. It keeps nothing past the latest item.

The stack's apps **own** what's captured. Calendar owns receipts; a recordings app (planned) will own conversations. Capture never becomes a store or a general inbox.

## Rules

1. **Everything lands in an owner.** Each capture goes to the app that owns that kind of thing. No catch-all inbox that grows forever.
2. **Apps say what they accept** (planned). A stack app declares in its `homestack.toml` what it takes, e.g. Calendar: images and PDFs with a date; Recordings: audio with a transcript. Capture reads that list from the dashboard, so a new destination needs no app update.
3. **Models live with the owner.** Reading a receipt, transcribing a conversation properly, separating speakers: the receiving app does it. Capture does only what must happen on the phone (edges, a date, a live draft of the words).
4. **The outbox never loses anything** (planned, with the first upload of recordings). An item stays on the phone until its destination confirms it, retrying in the background. Recordings can't be made again.

Until a destination exists, an item leaves through the phone's share sheet, as scans always have.

## Conversations

| Step | Where | Built | Planned |
|---|---|---|---|
| Record | Capture (foreground service: screen off is fine) | ✓ | |
| Live text while talking | The phone's own speech recogniser, offline when the language is on the phone | ✓ (Android 13+, English / Cantonese / Mandarin) | |
| Final transcript, speakers (A, B, C…) | The recordings app, transcribing on the Mac mini (Whisper large-v3-turbo through MLX; SenseVoice for mixed Cantonese/English) | | ✓ |
| Rename / merge speakers, search | The recordings app's web page | | ✓ |
| Where it goes | Share sheet (audio `.m4a`, transcript `.txt`) | ✓ | Upload to the recordings app |

Why the mini for the final transcript: the same best model on every phone, speaker separation (no phone engine does it), and it stays at home. Live text from the mini would trail speech by 1–2 s over Tailscale, fine for reading along, but it needs a connection; the phone's engine is instant and works offline, so it stays as the live draft.

Apple devices aren't covered by Capture (it's Android). They'd record through the recordings app's web page.
