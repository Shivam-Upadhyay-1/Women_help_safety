# Haven companion (chatbot)

A text companion that helps a person who may be in danger: it answers from Haven's safety guidance,
knows the live situation (SOS, who has been told, position, crowd, nearby places), and can act through
the app. Page: **Companion**; a compact version sits on the **Emergency** page during an SOS.

## Setup

1. **AI keys.** Add one or more Groq keys to the project's `.env` (never commit it):
   ```
   GROQ_API_KEYS=gsk_first,gsk_second,gsk_third
   ```
   (`GROQ_API_KEY=` with a single key also works.) Each message goes to the next key in turn
   (`backend/app/companion/keys.py`). A key that hits Groq's limit rests for the time Groq gives and the call
   moves straight on to the next key; a refused key is set aside for an hour; if every key is resting for
   10 s or less the companion waits for the first one, otherwise it answers with its built-in script.
   The free tier allows 8,000 tokens per minute per key and a call uses about 900–1,600 tokens, so five keys
   handle roughly 10 messages a minute. Keys never appear in logs (only their last four characters).
   Model and limits are in `config/map_settings.json` → `companion` (default `openai/gpt-oss-120b`).
   Check the keys and real answers with `python backend/tests/live_check_companion.py` (uses quota; the normal
   tests never call the AI).
2. **Embedding model.** `all-MiniLM-L6-v2` is read from the Hugging Face cache
   (`~/.cache/huggingface/hub/models--sentence-transformers--all-MiniLM-L6-v2`). On a new machine, put a
   copy of that model folder (with `model.safetensors`, `config.json`, `tokenizer.json`) anywhere and set
   `HAVEN_EMBED_MODEL_DIR` to it. It runs in plain numpy (no torch): ~100 MB of memory, ~0.1 s per message.
3. **Database.** `psql -f backend/sql/schema.sql` adds `companion_docs` and `companion_messages`.
4. **Guidance.** The API loads new or changed files from `backend/knowledge/*.md` when it starts. After
   editing them while it runs: `python backend/scripts/load_guidance.py`.

## How it works

- **One vector store** (`companion_docs`): Haven's safety guidance and each user's own notes ("remember
  that I take the 9 pm bus"). Each guidance section also has example questions (`asks:`), matched
  question-to-question, so "people are pushing and I can't breathe" finds the crowd-crush entry.
- **Two attention blocks** decide what the model sees and how it must answer:
  - **Normal**: the user's notes, relevant guidance, a one-line status, the last 8 turns; a complete,
    friendly answer.
  - **SOS** (an alert is active, or the message looks like danger): live status first (alert time, who got
    SMS/calls/email, position, crowd, nearest places P1–P3), only emergency guidance, the last 4 turns; at most
    70 words: the most important step, up to 3 numbered steps, one check-in question.
- **Actions.** Direct: check in (answer buttons), suggest places, open the walking route to a place, open a
  page, remember or forget a note. **Tap to confirm** (the model can only offer them): start SOS, call the
  trusted circle again, end the SOS, share location.
- **When the AI service is unavailable** (no key, limit reached, no internet): in SOS mode a built-in
  script answers with the best-matching guidance, the nearest place, 112, and the same buttons; in normal
  mode it says it cannot answer fully and shows the matching guidance. The SOS check-in ("Are you safe
  right now?") is always built in, so it appears instantly.
- **Privacy.** Conversations are kept 7 days and can be deleted from the Companion page; notes stay until
  forgotten; both are deleted with the account.

## Known limits

- Search understands English best (MiniLM is an English model); the AI replies in the user's language.
- The safety guidance is written for the prototype and **not yet checked by a safety, legal or medical
  expert**; helpline numbers must be confirmed before a public launch.
- Text only; voice comes later.
