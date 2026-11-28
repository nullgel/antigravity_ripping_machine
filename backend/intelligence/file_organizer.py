import logging
import os
import re
import shutil
from pathlib import Path
from typing import Optional
import httpx

logger = logging.getLogger("agrm.file_organizer")


class FileOrganizer:
    def __init__(self, media_dir: Path | str, plex_url: str = "", plex_token: str = ""):
        self.media_dir = Path(media_dir)
        self.plex_url = plex_url.rstrip("/")
        clean_token = (plex_token or "").strip()
        if clean_token.lower().startswith("x-plex-token:"):
            clean_token = clean_token.split(":", 1)[1].strip()
        self.plex_token = clean_token

    def sanitize_filename(self, name: str) -> str:
        """Removes illegal filesystem characters while preserving clean punctuation."""
        return re.sub(r'[\\/*?:"<>|]', "", name).strip()

    def combine_episode_titles(self, title1: str, title2: Optional[str] = None, is_multi: bool = False) -> str:
        """Combines two episode titles into a clean string, e.g. for two-part episodes or split segments."""
        clean1 = self.sanitize_filename(title1)
        if not title2:
            return f"{clean1} (Parts 1 & 2)" if is_multi else clean1

        clean2 = self.sanitize_filename(title2)
        patt = r'[\s,\-_(\[]+(?:part|pt)[\s.:_-]*[12iIvV]+[\s)\]]*$'
        base1 = re.sub(patt, '', clean1, flags=re.IGNORECASE).rstrip(' :,-_').strip()
        base2 = re.sub(patt, '', clean2, flags=re.IGNORECASE).rstrip(' :,-_').strip()

        if base1 and base1.lower() == base2.lower():
            return f"{base1} (Parts 1 & 2)"
        elif clean1.lower() == clean2.lower():
            return f"{clean1} (Parts 1 & 2)"
        else:
            return f"{clean1} & {clean2}"

    def build_destination_path(
        self,
        show_title: str,
        season: int = 1,
        episode: Optional[int] = None,
        episode_title: str = "",
        year: Optional[int] = None,
        second_episode: Optional[int] = None,
        second_title: Optional[str] = None,
        media_type: str = "tv",
        disc_type: Optional[str] = None
    ) -> Path:
        """
        Builds a strict Plex-compliant directory and file path:
        TV:
          Television/Show Name (Year)/Season 01/Show Name - S01E01 - Title.mkv
          Television/Show Name (Year)/Season 01/Show Name - S01E01-E02 - Title (Parts 1 & 2).mkv
        Movie:
          Movies/Movie Title (Year).mkv
          Movies/Movie Title (Year) - 4K.mkv
          Movies/Movie Title (Year) - Extra-featurette.mkv
        """
        if media_type == "movie":
            clean_title = self.sanitize_filename(show_title or episode_title)
            movie_str = f"{clean_title} ({year})" if year else clean_title

            if episode_title and episode_title != show_title and episode_title.lower() != "movie":
                clean_extra = self.sanitize_filename(episode_title)
                if not any(tag in clean_extra.lower() for tag in ["-featurette", "-behindthescenes", "-short", "-other", "-deleted", "-trailer", "-scene", "-interview"]):
                    filename = f"{movie_str} - {clean_extra}-featurette.mkv"
                else:
                    filename = f"{movie_str} - {clean_extra}.mkv"
            else:
                disc_fmt = (disc_type or "").upper()
                if "4K" in disc_fmt or "UHD" in disc_fmt:
                    filename = f"{movie_str} - 4K.mkv"
                else:
                    filename = f"{movie_str}.mkv"
                    movies_dir = self.media_dir / "Movies"
                    if (movies_dir / filename).exists() and disc_fmt:
                        if disc_fmt in ("BD", "BLURAY", "BLU-RAY") or "BD" in disc_fmt or "BLURAY" in disc_fmt or "BLU-RAY" in disc_fmt:
                            suffix = "BD"
                        elif "DVD" in disc_fmt:
                            suffix = "DVD"
                        else:
                            suffix = self.sanitize_filename(disc_fmt)
                        if suffix:
                            filename = f"{movie_str} - {suffix}.mkv"

            return self.media_dir / "Movies" / filename

        clean_show = self.sanitize_filename(show_title)
        tv_dir = self.media_dir / "Television"
        show_folder_name = None

        if tv_dir.exists():
            clean_show_lower = clean_show.lower()
            try:
                for entry in sorted(tv_dir.iterdir()):
                    if entry.is_dir():
                        ent_lower = entry.name.lower()
                        # Prefer exact match without year first
                        if ent_lower == clean_show_lower:
                            show_folder_name = entry.name
                            break
                        # Otherwise match existing folder with premiere year (e.g. "Show (YYYY)")
                        if ent_lower.startswith(f"{clean_show_lower} ("):
                            show_folder_name = entry.name
                            break
            except Exception as e:
                logger.warning("Error scanning TV directory for existing show folder: %s", e)

        if not show_folder_name:
            show_folder_name = f"{clean_show} ({year})" if year else clean_show

        season_folder = f"Season {season:02d}"

        if episode is None:
            clean_ep_title = self.sanitize_filename(episode_title)
            if not any(tag in clean_ep_title.lower() for tag in ["-featurette", "-behindthescenes", "-short", "-other"]):
                filename = f"{clean_show} - {clean_ep_title}-featurette.mkv"
            else:
                filename = f"{clean_show} - {clean_ep_title}.mkv"
        elif second_episode:
            combined_title = self.combine_episode_titles(episode_title, second_title, is_multi=True)
            filename = f"{clean_show} - S{season:02d}E{episode:02d}-E{second_episode:02d} - {combined_title}.mkv"
        else:
            clean_ep_title = self.combine_episode_titles(episode_title, second_title, is_multi=False)
            filename = f"{clean_show} - S{season:02d}E{episode:02d} - {clean_ep_title}.mkv"

        dest = self.media_dir / "Television" / show_folder_name / season_folder / filename
        return dest

    def move_to_library(self, source_file: Path, destination_path: Path, copy_mode: bool = False) -> Path:
        """Moves or copies file to the destination path, creating parent folders."""
        destination_path.parent.mkdir(parents=True, exist_ok=True)
        logger.info("Exporting: %s -> %s", source_file, destination_path)

        src_str = str(source_file)
        dst_str = str(destination_path)

        if copy_mode:
            shutil.copyfile(src_str, dst_str)
        else:
            try:
                # Use copyfile to avoid copystat/chmod issues on ZFS/NFS datasets
                shutil.move(src_str, dst_str, copy_function=shutil.copyfile)
            except Exception as e:
                logger.warning("shutil.move failed (%s), attempting copyfile + unlink fallback...", e)
                shutil.copyfile(src_str, dst_str)
                try:
                    os.unlink(src_str)
                except Exception as unlink_err:
                    logger.warning("Failed to unlink source %s after copy: %s", src_str, unlink_err)

        return destination_path

    async def trigger_plex_refresh(self) -> bool:
        """Sends an async webhook to Plex Media Server to scan and update libraries."""
        if not self.plex_url:
            return False

        url = f"{self.plex_url}/library/sections/all/refresh"
        headers = {}
        if self.plex_token:
            headers["X-Plex-Token"] = self.plex_token

        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                res = await client.get(url, headers=headers)
                logger.info("Triggered Plex refresh (%s): status=%d", url, res.status_code)
                return res.status_code in (200, 204)
        except Exception as e:
            logger.warning("Failed to contact Plex at %s: %s", self.plex_url, e)
            return False
