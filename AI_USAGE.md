# AI usage

## Tools I used

- **Claude** (in the Claude app, with access to my project folder): planning, code, tests, documentation and debugging.
- **ChatGPT**: learning MCP concepts before I started, together with the official MCP documentation.
- **GitHub Copilot in VS Code**: as the real MCP client that uses my server (`docs/real-client/`).

## What I used them for

| Task | Tool | How much of the result I kept |
|---|---|---|
| Learning what MCP is (hosts, clients, servers, tools, resources, prompts, JSON-RPC, stdio and HTTP transports) | ChatGPT, MCP documentation | My own notes, written from both |
| Choosing the data and the plan | Claude | First dataset suggestion (OULAD) replaced by my choice of an employee database; plan reduced to one write tool at my request |
| Database build script | Claude | Kept after two fixes found when it ran on the real files |
| MCP server: tools, resources, prompts, safety rules | Claude | Kept; several parts changed after testing showed the SDK behaved differently than assumed (listed in `docs/ai-notes.md`) |
| Web host, page and live log | Claude | Kept; the page and the approval flow changed after I ran them and reported problems |
| Tests (201) | Claude | Kept; they run on my machine |
| Evaluation questions, answer key and runner | Claude | Kept; scoring and connection handling changed after my real runs failed |
| Proof with a real client | GitHub Copilot (VS Code) | Screenshots and transcript of a real session |
| Deployment: Dockerfile, the site password, Render settings | Claude | Kept; I created the Render service, set the password and the key, and checked the live site |
| README and this log | Claude | Edited for what goes in the repository |

## One thing the AI got wrong

In its first plan the AI said SQLite "fits the stdio setup", as if the database choice decided how the client talks to the server. I asked why we were not using HTTP instead. In answering, the AI corrected itself: the database and the transport are separate choices, and SQLite works the same with either. The actual reason for stdio is in the brief ("runs locally so that any MCP client can start it", and a backend "that starts your server"), which is how stdio works: the client starts the server. I used that reasoning in the decision log instead.

Other corrections, such as the evaluation scoring correct refusals as failures and a wrong first diagnosis of the connection errors, are listed with how they were found in `docs/ai-notes.md`.

## What I did without AI

- **Research:** I learned MCP from ChatGPT and the official documentation and wrote my own notes before starting.
- **Key decisions:**
  - replaced the suggested education dataset with an employee database I could explain;
  - kept a single write action (transfer) instead of two;
  - chose VS Code + GitHub Copilot as the real client so I could use my own account;
  - chose a neutral page style.
- **Questioning the AI's output:** asked why stdio and not HTTP, which exposed the wrong SQLite reasoning; asked how the front end, back end and MCP server relate, and for the code to be explained at a beginner level, so I could check and defend it.
- **Checking the design:**
  - asked the AI to verify that the dataset meets the brief (keys, volume, a write action) before building on it;
  - asked whether a web account (claude.ai, ChatGPT) could serve as the real client, and learned that web apps only connect to servers on the internet, while a local stdio server needs a desktop client, so I used VS Code + GitHub Copilot;
  - asked why each tool, resource and prompt exists, and checked that every tool maps to the questions users would ask;
  - asked whether the app supports follow-up questions, found that each question starts a new conversation, and added it to my one-more-week list in DECISIONS.md.
