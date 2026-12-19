# Spotify Stats Explorer

Desktop application built in Python for exploring Spotify listening history, calculating historical rankings, and generating animated timelapse videos (MP4).

## Features
- **Historical Ranking by Date:** Check your Top 10 / 50 / 100 / 1000 songs as of any selected date (with proper tie handling and a built-in calendar picker).
- **Top Songs & Artists by Time:** Rankings sorted by total listening time (minutes/hours).
- **Days at #1:** Cumulative tracking of how many days each track held the #1 spot.
- **Fast Search:** Normalized search ignoring Polish diacritics, spaces, and punctuation.
- **Timelapse Generator (MP4):** Renders animated bar chart races, line charts, and "days at #1" charts in 4 time-step presets.

## Requirements
- Python 3.10+
- `customtkinter`, `matplotlib`, `numpy`
- `ffmpeg` installed and available in system `PATH` (for MP4 export)

## Expected Database Schema (`spotify_stats.db`)
The app reads a local SQLite database with three tables:
- `historia_odtworzen` (`ts`, `ms_played`, `spotify_track_uri`)
- `utwory` (`spotify_track_uri`, `artysta_id`, `tytul`, `dlugosc_ms`)
- `artysci` (`id`, `nazwa`)

## Roadmap
- [ ] Dynamically detect the start date from the database instead of hardcoding `2021-01-01`.
- [ ] Add English language support (UI labels, chart titles, and date formatting).
- [ ] Split the main script into separate modules (`data`, `timelapse`, `ui`).

*(Personal database files and generated videos are excluded via `.gitignore`.)*
