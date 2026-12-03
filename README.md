# ToledoDL

Simple tool for downloading recorded classes (video lectures) from **KU Leuven Toledo** (Blackboard Ultra / Kaltura), so you can watch them offline.

Free, open source, Windows. Made by a student, for students.

> For recordings of courses **you are enrolled in**, for personal study use. Check your university's rules on offline copies of recordings.

## Download

1. Go to the [**Releases page**](https://github.com/zakkenrollerabdullahouleh/ToledoDL/releases/latest).
2. Download **ToledoDL.zip**.
3. Right-click the zip, choose **Extract All**, and open the extracted folder.
4. Double-click **ToledoDL.exe**.

Keep the whole folder together. The exe doesn't work on its own, and it can't be run from inside the zip.

**Requirements:** Windows and Microsoft Edge (already installed on Windows 10/11).

> Windows may show a blue "Windows protected your PC" screen because the app isn't code-signed. Click **More info**, then **Run anyway**.

## How to use

1. Choose **Edge** and click **Open browser**. A browser window opens on Toledo.
2. Log in to Toledo in that window. You only need to do this once, your login is remembered.
3. Open a class recording and press **play**.
   - **Auto tab:** just click around in the browser. Videos are captured while you watch.
   - **Manual tab:** paste a link to a recording and press **Open**.
4. After a few seconds the video shows up in the list in the app. Pick the one with the biggest size for the best quality.
5. Choose a folder, check the file name (it's named after the recording) and click **Download**.
6. When the bar says **Complete**, click **Show in folder**.

Use Edge or Firefox for this. Chrome and Brave don't expose the video segments the tool relies on.

## Updates

The app checks for new versions when it starts. If there is one, it asks "Update available, install now?" and updates itself. Your login is kept.

## Troubleshooting

| Problem | What to try |
|---|---|
| Nothing shows up in the list | Make sure the video is really playing in the browser window the app opened, and wait about 10 seconds. |
| Download fails | The video links expire. Play the recording again to capture a fresh link, then download. |
| "Failed to load Python DLL" | You're running the wrong folder or an incomplete copy. Extract the whole zip and run `ToledoDL.exe` from the extracted folder. |
| Edge doesn't start | Install Microsoft Edge, or run the Python version (below) and pick Firefox. |
| Asked to log in every time | Don't delete the folder `.toledo_dl_profile` in your user folder. |

## Run from source (optional)

```
pip install playwright requests
python toledo_dl.py
```

Needs Python 3.10 or newer. Firefox is downloaded automatically the first time you pick it.

## Building the exe yourself

Install Python 3.13, put `toledo_dl.py` and `build.bat` in a folder, and double-click `build.bat`. The app ends up in `dist\ToledoDL`.

## Keywords

KU Leuven, Toledo, Blackboard Ultra, Kaltura, lecture recordings, video downloader, download class recordings, offline lectures, Python, Playwright.

## Disclaimer

This project is not affiliated with or endorsed by KU Leuven, Blackboard or Kaltura. Use it only for your own courses and follow your institution's rules. You are responsible for how you use it.
