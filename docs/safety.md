# Safety and consent

This is a summary of the rules the code is built around, as of December 2026. It isn't legal advice; check the rules where you and the people you call or meet are.

## Calls

| Rule | Why | Where it's enforced |
| --- | --- | --- |
| Say it's an AI in the first sentence and never claim to be human | California, Maine, New Jersey and Utah have bot-disclosure laws; honesty is also what keeps restaurants willing to talk | `calls/prompt.py` opening line; `calls/guard.py` blocks human claims before they're spoken |
| Identify who it's calling for | The FCC treats AI voices as "artificial voice" under the TCPA (2024), which also requires identifying the caller at the start | Opening line names you |
| Never give payment details; pay at pickup | A wrong number read out can't be taken back, and phone card details are a fraud target | Prompt, payment guard, no card data anywhere in the context |
| Only your approved order, within budget | The model shouldn't improvise on your money | `calls/order.py` rejects other items, quantities and over-budget totals |
| Don't record by default | Illinois, California and other states require every party's consent to record | Transcripts stay in memory unless you turn them on; then the opening line says the call is transcribed |
| Sandbox first, then an allowlist, outside busy hours, a few calls a day | Restaurants are busy; one bad call costs goodwill | `calls/policy.py` |
| Hand off when they won't deal with an AI | Their call to make | Refusal guard ends the call as handed off |

## Meetings

| Rule | Why | Where it's enforced |
| --- | --- | --- |
| The bot's name says it's an AI notetaker | Everyone in the call should know | `meetings/session.py` refuses a name without "AI" |
| Attend without you only when the host agreed | Zoom, Meet and Teams leave admission to the host; consent matters most when you're not there | `--host-agreed` plus your approval |
| No voiceprints, no audio | An Illinois suit argues speaker-recognition voiceprints are biometric data under BIPA | Speaker names come from the platform; audio is never stored |
| Purge transcripts on a schedule | Less kept, less exposed | `assistant purge`, `KEEP_TRANSCRIPT_DAYS` |
| Skip sensitive meetings | Legal, HR and health discussions shouldn't go to a notetaker | Your call; don't send the bot |
| Follow-ups are drafts | Anything sent in your name should be read by you first | `attend` drafts; nothing is sent |
