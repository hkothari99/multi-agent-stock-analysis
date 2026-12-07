"""
Institutional Packaging Script for Indian Quant Trading Platform
Creates a clean, production-ready, sanitized .zip archive of the entire codebase.
Excludes secrets (.env), runtime SQLite databases (.db), __pycache__, and git artifacts.
"""
import os
import zipfile
import sys

def package_project(output_zip: str = "indian-quant-trading-platform.zip"):
    project_root = os.path.dirname(os.path.abspath(__file__))
    zip_path = os.path.join(project_root, output_zip)

    # Patterns to exclude
    EXCLUDE_DIRS = {"__pycache__", ".git", ".idea", ".vscode", "venv", ".venv"}
    EXCLUDE_EXTS = {".pyc", ".pyo", ".pyd", ".db", ".db-wal", ".db-shm", ".log"}
    EXCLUDE_FILES = {".env", "tunnel_url.txt", output_zip}

    included_count = 0
    total_uncompressed_bytes = 0

    print(f"Creating sanitized institutional package: {zip_path}")

    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zipf:
        for root, dirs, files in os.walk(project_root):
            # Prune excluded directories
            dirs[:] = [d for d in dirs if d not in EXCLUDE_DIRS]

            for file in files:
                if file in EXCLUDE_FILES:
                    continue
                file_ext = os.path.splitext(file)[1].lower()
                if file_ext in EXCLUDE_EXTS:
                    continue

                abs_file = os.path.join(root, file)
                rel_file = os.path.relpath(abs_file, project_root)

                # Security safeguard: never include secrets
                if file == ".env" or file.endswith(".env"):
                    continue

                zipf.write(abs_file, arcname=os.path.join("indian-quant-trading-platform", rel_file))
                included_count += 1
                total_uncompressed_bytes += os.path.getsize(abs_file)

    zip_size_mb = os.path.getsize(zip_path) / (1024 * 1024)
    print(f"Package successfully created: {zip_path}")
    print(f"Total files included: {included_count}")
    print(f"Uncompressed size: {total_uncompressed_bytes / (1024 * 1024):.2f} MB")
    print(f"Compressed archive size: {zip_size_mb:.2f} MB")
    return zip_path

if __name__ == "__main__":
    package_project()
