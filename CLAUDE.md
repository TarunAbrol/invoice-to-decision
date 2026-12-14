# Working rules for this project

This repo is the Invoice to Decision app (Python + Streamlit). `SPEC.md` says what to build next. Read `SPEC.md` in full at the start of the first session, and `PROGRESS.md` (once it exists) at the start of every session.

1. **Follow the milestones in SPEC.md section 11, in order.** Finish one, run its checks, commit, then update `PROGRESS.md` with what's done, what's next and any open questions. Sessions may end suddenly; `PROGRESS.md` must always let the next session continue.
2. **Plan briefly, then build.** State the plan for each milestone in a few lines. Ask the owner only when the spec is silent on something that changes what users see, or before anything irreversible.
3. **The AI reads; the rules decide.** Never let an AI call make or change a decision. Don't change decision rules except where SPEC.md says so. `python run_all.py` (or the pytest regression) must stay green after every change.
4. **Readable code over clever code.** The owner must be able to explain every line. Short functions, clear names, a one-line comment on each check saying what it catches and why an AP team cares.
5. **Tests before refactors.** `pytest` must pass with no API keys and no network. Never weaken a test to make it pass; fix the code.
6. **Check current docs** for each AI provider's SDK before writing its code, and for Streamlit Community Cloud before deploying.
7. **Secrets and identity.** Never commit, print or log API keys or tokens. Use repo-local git identity only (never `--global`). Let the owner do every sign-in and paste every key themselves.
8. **Keep the repo about the app.** README, comments and commit messages describe the product and how it works, nothing else.
