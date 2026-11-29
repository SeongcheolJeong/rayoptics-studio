"""Launch the single-user RayOptics Studio server."""
import argparse
from pathlib import Path

import uvicorn


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--home", type=Path, help="Studio project and draft directory")
    parser.add_argument(
        "--data-dir", type=Path,
        help="Patent DB and Results directory (default: RAYOPTICS_STUDIO_DATA_DIR or <Studio home>/data)",
    )
    args = parser.parse_args()

    from .studio_platform import create_platform

    packaged_web = Path(__file__).with_name("web")
    app = create_platform(
        home=args.home,
        data_dir=args.data_dir,
        web_root=packaged_web if (packaged_web / "index.html").is_file() else None,
    )
    uvicorn.run(app, host="127.0.0.1", port=args.port)
