"""Install the pinned recognition models outside the user's projects."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from faster_whisper.utils import download_model
from speedcut.project import LOCAL

REVISIONS = {
    "small": "536b0662742c02347bc0e980a01041f333bce120",
    "large-v3": "edaa852ec7e145841d8ffdb056a99866b5f0a478",
}


def main():
    root = Path(os.environ.get("SPEEDCUT_MODELS") or LOCAL / "models").expanduser()
    root.mkdir(parents=True, exist_ok=True)
    for name, revision in REVISIONS.items():
        dest = root / name
        if (dest / "model.bin").is_file() and (dest / "tokenizer.json").is_file() and (dest / "config.json").is_file():
            print("이미 설치됨 ·", name)
            continue
        print("받아쓰기 모델 다운로드 ·", name, flush=True)
        with TemporaryDirectory(dir=root) as temp:
            download_model(name, output_dir=temp, revision=revision)
            dest.mkdir(exist_ok=True)
            for part in Path(temp).iterdir():
                if part.is_file():
                    part.replace(dest / part.name)


if __name__ == "__main__":
    main()
