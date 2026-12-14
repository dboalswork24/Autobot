# Autobot in ChatGPT

Download the [plugin ZIP](../Autobot.zip) without extracting it. On ChatGPT web open **Plugins → Add ZIP file**, select it and keep it personal. Choose **Upload plugin** if your workspace uses that label. Availability depends on workspace permissions. Do not upload the repository ZIP. The package contains a skill and two Python scripts. Rebuild after source changes with `python build_plugin.py`.

Start with “Autobot, I can pick up a used PS1 for $20. What resale price do I need to net $15?” Expect $51.86 with the default costs. Photo identification and public web research use the host's available tools. Financial scenarios and quote calculations can run offline.

## Live research and scanner history

After the pricing changes and this integration reach main, ChatGPT Work sessions with Python, PyNaCl, and the owner's authorized GitHub CLI can dispatch the new workflow. A GitHub connection alone does not guarantee shell access. The client needs permission to trigger repository dispatch events and read Actions artifacts. No secrets belong in prompts, the ZIP or client configuration. If unavailable the skill can still provide estimates and web research, with the limitation stated.

Ask “Autobot, research a used Sony PlayStation 1 console” or “Autobot, show my recent deals.” The owner-only research workflow shares the scanner's daily usage and best-effort cache. Dispatch metadata includes a public model, condition, operation and temporary public key. Treat product searches as public. Private costs, images and listing links stay out of dispatches. Each result is sealed for that request and stored as an encrypted one-day artifact. A client timeout can still consume quota.

Each successful sold-enabled eBay scan saves an encrypted summary in the existing Actions cache for up to 48 hours. The history key derives from the existing SoldComps secret. Rotation or cache loss can make prior results unavailable. Recent reports cover the past 24 hours starting with the first updated scan. Amazon leads come from the current public feed. Discord continues receiving scheduled alerts. ChatGPT retrieval is on demand. No Cloudflare deployment is required.

The workflow and client are restricted to dboalswork24/Autobot. Removing the chat workflow disables live access. Remove the plugin separately through ChatGPT settings.

Version 2.1 adds a local inventory summary with GTIN duplicate warnings, optional expected return losses, and sell-through for a supplied matched cohort. Keep your own ledger between sessions. No private inventory is sent to GitHub. A partial sold sample cannot establish sell-through.

If the artifact storage host is blocked, the client reads the same sealed reply from the GitHub Actions run log. Ciphertext remains visible for the log retention period. The one-time private key stays in memory on the requesting client. This fallback uses no additional provider calls.
