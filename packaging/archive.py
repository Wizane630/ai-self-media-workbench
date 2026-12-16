from importlib.metadata import distributions
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile


def main():
    root = Path(__file__).resolve().parents[1]
    package = root / "build" / "bundle" / "Gaojian"
    if not (package / "Gaojian.exe").is_file():
        raise SystemExit("Build the Windows executable first.")
    release = root / "release"
    release.mkdir(exist_ok=True)
    result = release / "Gaojian-Windows-x64.zip"
    with ZipFile(result, "w", ZIP_DEFLATED, compresslevel=3) as archive:
        for item in package.rglob("*"):
            if item.is_file():
                archive.write(item, item.relative_to(package.parent).as_posix())
        archive.write(root / "packaging" / "install.cmd", "install.cmd")
        archive.write(root / "restore.cmd", "restore.cmd")
        archive.write(root / "README.md", "README.md")
        for distribution in distributions():
            for file in distribution.files or ():
                if file.name.lower().startswith(("license", "copying", "notice")) and ".dist-info" in str(file):
                    archive.write(distribution.locate_file(file), "licenses/python/" + file.as_posix())
        for name in ("react", "react-dom", "@phosphor-icons/react"):
            directory = root / "node_modules" / name
            for item in directory.glob("LICENSE*"):
                archive.write(item, f"licenses/frontend/{name}/{item.name}")
    print(result.name, result.stat().st_size)


if __name__ == "__main__":
    main()
