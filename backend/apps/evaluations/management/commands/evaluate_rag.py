import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from apps.evaluations.retrieval import evaluate_dataset


class Command(BaseCommand):
    help = "Run the deterministic synthetic DocQA retrieval and chunking comparison."

    def add_arguments(self, parser):
        parser.add_argument("--dataset", type=Path, default=Path("synthetic_data/evals/docqa_v1.json"))
        parser.add_argument("--output", type=Path)

    def handle(self, *args, **options):
        try:
            report = evaluate_dataset(options["dataset"])
        except (OSError, ValueError, KeyError) as exc:
            raise CommandError(str(exc)) from exc
        encoded = json.dumps(report, indent=2, ensure_ascii=False)
        if options["output"]:
            target: Path = options["output"]
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(encoded + "\n", encoding="utf-8")
            self.stdout.write(f"Report saved to {target}")
        self.stdout.write(encoded)
