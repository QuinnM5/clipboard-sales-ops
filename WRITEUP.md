# Write-up

## Matching approach

I crawl the Bellhaven site and match each location to CRM accounts by address first: street and ZIP, or street, city, and state when the ZIP is incorrect. Next comes an exact name match within the same city, which catches Ashtabula's PO box. A similar name alone isn't enough to link accounts, which is why Union Square Senior Living and the Colorado Amberly Manor were rejected. Each match is checked for an incorrect parent, outdated name, stale address, or duplicates. Every proposed fix generates a review card with its supporting evidence and exact API calls. Nothing is written until a reviewer approves it, and reviewed cards don't reappear on subsequent runs. Following the billing SOP, Marietta and Tiffin received new Bellhaven accounts while their old accounts remained untouched. Lima and Findlay had no AR and were moved directly. Sandusky's buyer, Millstone, already had an account at the same address, so I linked to it rather than creating a duplicate. Accounts missing from the website with no identifiable successor were marked as Needs Review.

## How I used AI tools

I used Claude Code to build the pipeline and review app, while making each decision myself based on the brief. Independent reviewer agents checked the plan and code without seeing my original reasoning. One caught a rule that would have incorrectly inactivated a billing account, while another made a claim I investigated and dismissed. I ran 71 tests against a mock CRM and rehearsed the review process on a simulated copy first. After the three decisions in the video, Claude applied the remaining 28 from a checklist I approved.

## What I'd build next

I'd move contacts off duplicate accounts, sync administrators from the website, and move the decision log into shared storage so the pipeline can run automatically each day through GitHub Actions.

More detail: [docs/DETAILS.md](docs/DETAILS.md), [ARCHITECTURE.md](ARCHITECTURE.md).
