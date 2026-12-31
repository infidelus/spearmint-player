# Spearmint

A Cinnamon-native music player with a graphic equaliser and MusicBrainz tagging.

Spearmint is a straightforward music player for Linux Mint. It is built with
GTK 3 and GStreamer, the same building blocks as Mint's own applications, so
it follows your Cinnamon theme (light or dark), icons and fonts.

It aims to be a *good* music player, not one that does a million things.

## Features

Working now:

- **Music library**: scans your music folders into a fast local database.
  Browse by artist and album, or search titles, artists and albums. Rescans
  only read new or changed files, so they are quick even with tens of
  thousands of tracks.
  A folder on a USB drive or network share that is unplugged or switched
  off is left alone when the library is rescanned, so its tracks are not
  removed; they simply cannot be played (and Random Mix passes them over)
  until it is back. Before a track plays, Spearmint checks its file can be
  reached; if the server doesn't answer within 3 seconds the track is
  skipped (the window carries on working while it waits), and the rest of
  that folder's tracks are skipped straight away for the next 30 seconds.
  Taking a folder off the list (*Edit → Preferences → Library*) removes
  its tracks from the library, the queue and Random Mix's choices; the
  files themselves are never touched.
- **Plays the popular formats**: MP3, FLAC, Ogg Vorbis, Opus, AAC/M4A, ALAC,
  WMA, WAV, AIFF, APE and WavPack.
- **Gapless playback**: live albums and DJ mixes flow from one track to the
  next without a pause.
- **Player bar** along the bottom of the window: previous, rewind 10
  seconds, play/pause, stop, fast-forward 10 seconds, next, a seek bar, shuffle,
  repeat and volume. Click the cover thumbnail to see it full size.
- **Play queue**: drag a track by its handle (⋮⋮) to reorder
  (select several, with Shift+click or Ctrl+click, to move them together), *Play Next*,
  *Add to Queue*,
  shuffle and repeat (all tracks or the current track). The queue and your
  place in it are remembered between sessions.
- **Following the playing track**: the queue and playlists scroll along so
  the playing track stays in view (unless you have scrolled elsewhere to
  look at something). *View → Show Playing Track* (Ctrl+J), or clicking the
  track title in the player bar, jumps to it and selects it.
- **Random Mix**: *Playback → Random Mix* (Ctrl+R), or the *Random Mix*
  button on the Play Queue page, fills the queue with random tracks from
  your library and keeps adding more as you get near the end, so the music
  never runs out. Tracks played a while ago are tidied away from the top
  of the queue. Starting a mix keeps the track that is playing and
  replaces the rest of the queue; playing an album or playlist ends the
  mix. Some music can be left out (*Edit → Preferences → Random Mix*):
  - **Christmas music**, recognised by words such as "Christmas",
    "Jingle" or "Silent Night" in a track's title, album or genre. You can
    change the words, and choose to let Christmas music back in during
    December. *Show Left-Out Tracks…* lists what is being left out, so
    you can check nothing has been caught by mistake: untick a track that
    isn't Christmas music (a B-side on a Christmas single, say) and it
    stays in the mix.
  - **Christmas build-up** (an extra tick box): Christmas songs are mixed
    in from 1 December to New Year's Day, spaced out rather than bunched
    together. It starts at about one track in seven and slowly rises to one
    in four by the 23rd, then one in three on Christmas Eve. Christmas Day
    is mostly Christmas music, up to a share you choose (75% at first).
    Boxing Day is every other track, easing off to one in five by New Year.
    Except on 24, 25 and 26 December there are always at least two other
    tracks between Christmas songs. A small Christmas collection is not
    repeated too soon, so there may be fewer.
  - **Artists, albums and tracks you choose**: right-click them and choose
    *Leave Out of Random Mix*. Whole folders can be added in the
    Preferences.
- **Playlists**: create, rename and delete them, and add tracks from the
  right-click menu. Drag tracks to reorder them, one at a time or several
  selected together. They are saved as ordinary `.m3u8` files.
- **Track list columns**: track number, title, artist, album, year, genre,
  length, format and bitrate. Right-click a column heading to show or hide
  columns.
- **Cover art**: shows the embedded cover, or a `cover.jpg` / `folder.jpg`
  in the album folder.
- **Graphic equaliser**: ten bands from 30 Hz to 15 kHz, a preamp, and 16
  presets (Rock, Pop, Jazz, Classical, Bass Boost, Vocal, Loudness and
  more). Save your own presets too. Open it from the button in the player
  bar or *Playback → Equaliser* (Ctrl+E).
- **Tag editing**: right-click tracks and choose *Edit Tags…* (or
  Alt+Enter). Besides the usual fields, tabs hold every field a
  MusicBrainz look-up can fill in (release details, track details,
  credits and MusicBrainz IDs), so any of them can be corrected. When
  editing one track, the arrow buttons at the top (or Alt+Up / Alt+Down)
  move to the previous or next track in the list without closing the
  editor; if you have changed anything, you are asked to review and save
  it first. Edit one track or many at once; with several selected,
  fields that differ are only changed if you type in them, and *Number
  Tracks* numbers them 1, 2, 3… in order. Every change is listed for you
  to check before anything is written, and only the fields you change are
  touched (cover art and other tags are kept).
- **Renaming from a pattern**, Puddletag-style: right-click tracks and
  choose *Rename Files…* (or F2). For example `$num(%track%,2) - %title%`
  for file names and `%albumartist%/%album%` for album folders (add
  `/disc %discnumber%` to give each disc of a set its own folder). A live
  preview shows every change; clashes, and anything that would move files
  out of your music folder, are caught before anything happens. Cover
  images and other files move with their album folder, and the library,
  playlists and queue follow the files. Besides the fields above, patterns
  can use any MusicBrainz field, e.g. `%catalognumber%`; `%year%` is
  always just the year, `%date%` is Year exactly as it is stored and
  `%originaldate%` is the full original date. Every rename is recorded in
  `~/.local/share/spearmint/rename-log.txt`.
  *Then open Rename Files…*, under the changes you review after a
  MusicBrainz look-up, brings this up straight after the tags are written.
- **MusicBrainz look-up**: right-click an album (or its tracks) and choose
  *Look Up on MusicBrainz…* (Ctrl+M). Search by barcode, or by artist and
  album; releases with the same number of tracks as your files are listed
  first. You see how your files match the release's tracks, and its
  cover, before reviewing every change. For a set of discs ripped one at
  a time, Spearmint works out which disc your files are from (you can
  choose a different one). It fills in everything
  Puddletag's MusicBrainz source does, and a little more:
  - titles, artists, album artist, album, year (of the original release by
    default; *Edit → Preferences* can put the full date there instead),
    composer, and track and disc numbers with totals;
  - release details: original date, country, status, type, packaging,
    label, catalogue number, barcode, ASIN and format (CD, vinyl…);
  - track details: ISRC, when the recording was first released, and its
    comment (e.g. "original stereo mix");
  - credits: producer, engineer, mixer, arranger, conductor, remixer,
    lyricist and performers with their instruments;
  - MusicBrainz IDs for the release, release group, artists, recording,
    track, labels and disc.

  Each extra field can be switched off in *Edit → Preferences → Tags &
  Covers*, and there is an "only fill in empty fields" option. Curly
  apostrophes and quotes from MusicBrainz (’ “ ”) are made plain (' ")
  unless you switch that off. Tags are
  stored under the standard names MusicBrainz Picard uses, which other
  players and taggers (Puddletag included) understand. Your genres and
  comments are left alone.
- **New albums without tags**: when a library scan finds new albums whose
  tracks are missing basic tags (no album, no artist, titles that are
  just file names, or no track numbers), a bar at the top of the library
  offers to tag them. *Tag Them…* lists them; look each one up on
  MusicBrainz (the artist and album are guessed from the folder names if
  need be), review, and the tags and cover are written. *Ignore* stops an
  album being offered again. *File → Find Albums Needing Tags…* checks
  the whole library, and the offer can be switched off in Preferences.
- **Cover art**: covers from the Cover Art Archive (500 or 1200 pixels),
  or *Set Cover from File…* to use an image of your own. Covers can be
  embedded in the files and/or saved as `folder.jpg` in the album folder
  (see *Edit → Preferences → Tags & Covers*).
- **Review before writing**: tag edits, MusicBrainz look-ups and new covers
  are all shown first in a table with a row per track and a column per
  field. Double-click any value (or press F2) to correct it. To change a
  whole column, click its heading to select every track (or Ctrl/Shift+
  click to select some), then double-click any value in that column and
  what you type is used for all of them.
- **Lyrics**: *Find Lyrics…* (Ctrl+L) looks up lyrics for the selected
  tracks or a whole album on [LRCLIB](https://lrclib.net), a free lyrics
  database, and lists them for review before saving them in the files.
  Tracks that already have lyrics are skipped unless you say otherwise.
  Time-synced lyrics are saved with their time stamps so Spearmint can
  follow them; if you use other players that show the time stamps as
  text, switch this off in *Edit → Preferences → Tags & Covers* (or save
  them as `.lrc` files instead).
  If a track is missed, right-click it and choose *Search for Lyrics…*
  to search by hand: change the artist or title (lyrics are often listed
  under the singer rather than the composer), preview the results and
  pick the right one. Lyrics can also be corrected in *Edit Tags* on the
  Lyrics tab, which has its own *Find Online* and *Search…* buttons for
  looking one track's lyrics up without leaving the editor (they are
  saved with the other tags when you click Save).
- **Now Playing**: a page with a large cover, the song details and its
  lyrics. Time-synced lyrics highlight the line being sung and scroll with
  the music. If the track has no lyrics, Spearmint looks for them and
  shows them straight away, with a button to save them to the file. This
  only happens while the Now Playing page is on screen (not when the
  window is minimised or hidden in the tray), once per track; otherwise
  lyrics are only looked up when you ask.
- **System tray**: an icon in the panel shows what is playing when you
  hover over it. Click it to show or hide Spearmint, middle-click to play
  or pause, scroll over it to change the volume, and right-click for
  Play/Pause, Previous, Next, Show/Hide and Quit. Minimising hides the
  window in the tray; closing it can too, if you choose (*Edit →
  Preferences → Playback*). *Start minimised*, in the same place, starts
  Spearmint hidden in the tray (or minimised on the panel if minimising
  doesn't go to the tray). Opening music files with Spearmint still shows
  the window.
- **File manager and "Open With"**: after running `install.sh`,
  right-click music files, folders or playlists in Nemo for **Play with
  Spearmint**, **Add to Spearmint Queue** or **Play Next in Spearmint**
  (folders are searched in order, including their subfolders). Spearmint
  is also offered under *Open With*, and `./install.sh --default` makes
  it the default music player. The same works from a terminal:
  `spearmint FILES`, `spearmint --enqueue FILES`, `spearmint --play-next
  FILES`; if Spearmint is already open, the files go to it.
- **Backups**: *File → Back Up Now* saves Spearmint's settings (including
  the equaliser and your presets), the library database, the queue and
  your playlists in one .zip file, by default in *Documents/Spearmint
  Backups*. Automatic backups are made weekly (or daily or monthly), and
  only the last few are kept; backups you make yourself are never
  deleted. *File → Restore from Backup…* puts one back (after making a
  backup of the current state) and restarts Spearmint. Choose the folder
  and schedule in *Edit → Preferences → Backup*. Your music files are not
  included - use Linux Mint's own backup tool for those.
- **Layout**: drag the dividers between panes and columns to suit; your
  layout is remembered. *View → Reset Layout* puts everything back as it
  first was.
- **Notifications** (optional, in *Edit → Preferences → Playback*): a
  pop-up with the title, artist and cover when a new track starts while
  Spearmint is in the background.
- **Desktop integration**: the Cinnamon sound applet shows what is playing
  (with the cover) and has play/pause/next/previous buttons, and your
  keyboard's media keys work.

## Installing on Linux Mint

Spearmint needs a few packages, most of which Mint already has installed:

```bash
sudo apt install git python3-gi python3-gi-cairo gir1.2-gtk-3.0 gir1.2-gstreamer-1.0 gir1.2-gst-plugins-base-1.0 gir1.2-xapp-1.0 gstreamer1.0-plugins-good gstreamer1.0-plugins-bad gstreamer1.0-plugins-ugly gstreamer1.0-libav python3-mutagen
```

(`gir1.2-xapp-1.0` provides the system tray icon. Without it Spearmint
still works, just without the tray icon.)

Download Spearmint. These instructions use `~/Applications`, but any
folder you like will do: change the path in the commands below to match.

```bash
git clone https://github.com/infidelus/spearmint-player.git ~/Applications/spearmint-player
```

You can try it straight away:

```bash
~/Applications/spearmint-player/spearmint-player
```

To add it to your applications menu (under *Sound & Video*), to *Open
With* for music files, and to the file manager's right-click menu:

```bash
~/Applications/spearmint-player/install.sh
```

`install.sh` points the menu entries at wherever Spearmint is, so if you
move the folder later, run it again from the new place. Add `--default`
to also make Spearmint your default music player, or `--remove` to take
the menu and file manager entries away again (your library, playlists and
settings are kept).

To update to the latest version later:

```bash
git -C ~/Applications/spearmint-player pull
```

Then quit Spearmint (from the tray icon, if it has one) and start it again.
*Help → About* shows the build number, which goes up with every change.

The first time you start Spearmint it asks for your music folder. The first
scan of a large library takes a few minutes; music appears as it is found.
You can add more folders in *Edit → Preferences*.

## Keyboard shortcuts

| Key | Action |
| --- | --- |
| Space | Play / pause |
| Alt+Right | Next track |
| Alt+Left | Previous track (or back to the start of the track) |
| Alt+Down | Stop (Play then starts the track from the beginning) |
| Alt+Shift+Right | Fast-forward 10 seconds |
| Alt+Shift+Left | Rewind 10 seconds |
| Ctrl+U | Shuffle on/off |
| Ctrl+R | Random Mix on/off |
| Ctrl+E | Equaliser |
| Ctrl+F | Search the library |
| Ctrl+J | Show the playing track in the list |
| Alt+Enter | Edit the tags of the selected tracks |
| Alt+Up / Alt+Down | In the tag editor: previous / next track |
| F2 | Rename the selected tracks' files from a pattern |
| Ctrl+M | Look up the selected tracks on MusicBrainz |
| Ctrl+L | Find lyrics for the selected tracks |
| Ctrl+N | New playlist |
| Ctrl+S | Save the queue as a playlist |
| Delete | Remove the selected tracks from the queue or playlist |
| F5 | Rescan the library |
| Ctrl+Q | Quit |

## Where Spearmint keeps things

| What | Where |
| --- | --- |
| Settings | `~/.config/spearmint/settings.json` |
| Library database | `~/.local/share/spearmint/library.db` |
| Playlists | `~/.local/share/spearmint/playlists/` |
| Saved queue | `~/.local/share/spearmint/queue.json` |
| Record of renames | `~/.local/share/spearmint/rename-log.txt` |

Spearmint only changes your music files when you edit tags or rename
files, and always shows you the changes first. The library database can be deleted safely;
it is rebuilt on the next scan.

## Project layout

| File | What it does |
| --- | --- |
| `spearmint-player` | The launcher |
| `spearmint/app.py` | Starts the application |
| `spearmint/window.py` | The main window, and what plays when |
| `spearmint/player.py` | Playback, using GStreamer |
| `spearmint/equaliser.py` | Equaliser presets and window |
| `spearmint/tageditor.py` | The tag editor and "review changes" window |
| `spearmint/renamer.py` | Patterns, and renaming files and folders |
| `spearmint/renamedialog.py` | The Rename Files window |
| `spearmint/musicbrainz.py` | Talking to MusicBrainz and the Cover Art Archive |
| `spearmint/lookupdialog.py` | The Look Up on MusicBrainz window |
| `spearmint/extratags.py` | The extra MusicBrainz fields and how each format stores them |
| `spearmint/lyrics.py` | Finding lyrics (LRCLIB), synced lyrics and storing them |
| `spearmint/nowplaying.py` | The Now Playing page |
| `spearmint/lyricssearch.py` | The Search for Lyrics window |
| `spearmint/newalbums.py` | The Albums Needing Tags window |
| `spearmint/library.py` | The library database and folder scanner |
| `spearmint/tags.py` | Reading and writing tags and cover art, using Mutagen |
| `spearmint/playlists.py` | Loading and saving playlists |
| `spearmint/mpris.py` | Talking to the Cinnamon sound applet and media keys |
| `spearmint/notifications.py` | "Now playing" desktop notifications |
| `spearmint/tray.py` | The icon in the system tray |
| `spearmint/randommix.py` | Random Mix: choosing tracks, and what is left out |
| `spearmint/reachable.py` | Checking a track's file can be reached before playing it |
| `spearmint/backup.py` | Backing up and restoring Spearmint's data |
| `spearmint/widgets.py` | The track list and cover view |
| `spearmint/dialogs.py` | Preferences and other dialogue boxes |
| `spearmint/config.py` | Settings and file locations |

## Licence

MIT. See [LICENSE](LICENSE).
