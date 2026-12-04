"""Publish repository media referenced by the Modeling documentation."""
from pathlib import Path

from mkdocs.structure.files import File


def on_files(files, config):
    """Register the original images as site assets, without duplicating them."""
    root = Path(config.config_file_path).resolve().parent
    for image in sorted((root / "media" / "modeling").glob("*.png")):
        files.append(File(
            image.relative_to(root).as_posix(),
            src_dir=str(root),
            dest_dir=config.site_dir,
            use_directory_urls=config.use_directory_urls,
        ))
    return files


def on_page_markdown(markdown, page, config, files):
    """Resolve repository-relative image links within the generated site."""
    if page.file.src_uri == "MODELING_EXAMPLES.md":
        return markdown.replace("](../media/modeling/", "](media/modeling/")
    return markdown
