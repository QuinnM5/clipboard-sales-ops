# Write-up

The pipeline crawls the Bellhaven site, pulls the CRM and matches on address first (street and zip, or street, city and state), then on exact name within a city. A similar name alone never links an account, so Union Square Senior Living and the Colorado Amberly Manor became cards I rejected. Every change is a review card showing its evidence and the exact API calls. Nothing is written until I approve it, and decided cards don't return on a re-run.

Marietta and Tiffin have revenue and open AR, so their old accounts stay untouched and point to new Bellhaven accounts. Lima and Findlay have no AR and moved directly. Sandusky was sold, and Millstone Care of Sandusky already sits at its address, so I pointed the old account there instead of creating a second Millstone account. That is my one departure from the SOP's wording.

Alliance and Coldwater are off the site with no successor, so they're Needs Review; a missing web page doesn't prove a closure. The Bellhaven copy of each duplicate survives, and no copy with billing history is inactivated. I renamed nine accounts to the website's names (four differ only in spelling).

Claude Code wrote the code and I made each call against the brief. Reviewer agents that hadn't seen my reasoning checked the plan and code; one caught a rule that would have inactivated a billing account. 71 tests run against a fake CRM, and I rehearsed the review on a simulated copy first.

More detail: [docs/DETAILS.md](docs/DETAILS.md), [ARCHITECTURE.md](ARCHITECTURE.md).
