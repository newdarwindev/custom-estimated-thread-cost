"""Build the GitHub Pages download index for a tagged release."""

import argparse
import shutil
from html import escape
from pathlib import Path
from urllib.parse import quote


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tag")
    parser.add_argument("artifacts", type=Path)
    parser.add_argument("site", type=Path)
    args = parser.parse_args()

    downloads = args.site / "downloads"
    shutil.copytree(args.artifacts, downloads)
    links = "\n".join(
        f'<li><a href="downloads/{quote(path.name)}">{escape(path.name)}</a></li>'
        for path in sorted(downloads.iterdir())
        if path.is_file()
    )
    tag = escape(args.tag)
    (args.site / "index.html").write_text(
        f"""<!doctype html>
<html lang="en">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>custom-estimated-thread-cost {tag}</title>
<style>
body {{ font: 1rem/1.55 system-ui, sans-serif; max-width: 50rem; padding: 1.5rem; margin: auto; overflow-wrap: anywhere; }}
:root {{ color-scheme: light dark; }}
</style>
<main>
<h1>custom-estimated-thread-cost {tag}</h1>
<p><a href="https://github.com/newdarwindev/custom-estimated-thread-cost/releases/tag/{quote(args.tag)}">GitHub release</a></p>
<h2>Test coverage</h2>
<ul>
<li><a href="coverage/">Browse the coverage report</a></li>
<li><a href="coverage.xml">Download coverage XML</a></li>
</ul>
<h2>Build artifacts and test recording</h2>
<ul>
{links}
</ul>
</main>
</html>
""",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
