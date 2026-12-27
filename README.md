# ForgeCut

An AI video editor for Windows. Every automatic edit is shown on a timeline, so you can fix any mistake by hand.

ForgeCut is built one phase at a time. **All 12 phases work now:** import or download videos, pick a genre, make a finished video, a vertical reel or a wide film with one button, watch the agents edit it, fix everything by hand, ask an AI for changes, turn a long video into shorts, put your brand on it, and export an MP4. The full plan is in [docs/SPEC.md](docs/SPEC.md).

## Start

Double-click `ForgeCut.bat`. Or make the Windows program once (see [below](#make-the-exe)), and open `dist\ForgeCut\ForgeCut.exe`: it needs no Python and no FFmpeg.

![ForgeCut with the colors of a film](docs/phase10.png)

## Set up

You need Windows, Python 3.11 or 3.12, and FFmpeg (`winget install Gyan.FFmpeg`).

```powershell
py -3.11 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

### Faster speech

With an NVIDIA graphics card (2 GB or more), also run this. It downloads 1.3 GB, and turning speech into words becomes several times faster.

```powershell
.venv\Scripts\python -m pip install --no-cache-dir -r requirements-gpu.txt
```

### Make the .exe

This makes a folder `dist\ForgeCut` that needs no Python and no FFmpeg, for Windows 10 and 11. It takes about 5 minutes and tries the result by itself.

```powershell
.venv\Scripts\python -m pip install --no-cache-dir -r requirements-build.txt
```

```powershell
.venv\Scripts\python tools\build_exe.py
```

- Add `--gpu` for the libraries that make speech faster with an NVIDIA card. The folder then has 3.0 GB in place of 1.3 GB.
- Add `--zip` for one file that you can give to others.
- Keep the whole folder together, in a place where you may save files, so not in Program Files. What ForgeCut saves for itself is in its folder `data`. A new build leaves that alone.
- It starts with an empty `data`: to go on with your own genres, effects, settings and speech model, copy the folder `data` of this project into it.
- Windows may warn that it doesn't know the program, because it is not signed: **More info**, then **Run anyway**.

## Shortcuts

| Key | What it does |
| --- | --- |
| Space | Play or pause |
| Left / Right | One frame back or forward |
| Home / End | Go to the start or end |
| M | Mute |
| Ctrl+I | Import media |
| Ctrl+D | Download videos |
| J / K / L | Play backward, pause, play. Press J or L again to go faster |
| B | Show the original, or your edit again |
| S | Split at the playhead |
| Z | Add a zoom at the playhead |
| F | Show all effects and add one |
| Ctrl+M | Make a documentary of a text, video or sound |
| Ctrl+L | Make a coding edit of a song |
| Ctrl+1 / Ctrl+2 / Ctrl+3 | Show the timeline, the layers, or Fusion |
| Ctrl+4 | Show or close the graph |
| Ctrl+Shift+K | Keep what is selected in the resources |
| Alt+Left / Alt+Right | Go to the mark before, or the next one |
| Delete | Delete what is selected |
| Ctrl+X / Ctrl+C / Ctrl+V | Cut, copy, paste clips |
| Ctrl+Shift+D | Duplicate |
| Ctrl+Z / Ctrl+Y | Undo, redo |
| + / - / Shift+Z | Zoom the timeline in, out, or show everything |
| Ctrl+E | Auto Edit |
| Ctrl+G | Choose or change the genre |
| Ctrl+R | Review the edits one by one |
| Ctrl+K | Check for problems |
| Ctrl+J | Ask the AI |
| Ctrl+Shift+E | Export |
| Ctrl+T | Analyze the selected file |
| Ctrl+N / Ctrl+O / Ctrl+S | New, open, save |
| Tab, then Enter | Move to a button, then press it |

## Resources

The panel on the left holds everything you need for your video: clips, sounds, pictures, 3D models, notes, and pieces of your edit that you want to use again.

![Folders, stars, kept titles and a note in the resources](docs/resources.png)

- **Folders:** press the folder button, then drag things into the folder. A folder that you drop from Windows becomes a folder here too. Right-click one to give it a color.
- **Stars, colors, search:** click the star on a card, or right-click a card for a color. The button beside the search shows only one kind, one color or your stars, and sorts the list. The first button at the top shows large pictures.
- **Keep a piece of your edit:** select a title, an effect, a clip or several of them on the timeline and press **Ctrl+Shift+K**. Drag it back to the timeline as often as you want, or double-click it.
- **Notes:** **+ > New note** is for ideas, texts and lists.
- **Always here** is a second shelf that you see in every project, for your logo, your music or your name tag. Right-click a card and choose **Keep for every project**.

ForgeCut never moves or copies your files. When you delete a card, the file stays on your PC.

## Movement: marks and the graph

Almost every setting in the Inspector has a ◆ button. It makes the setting change over time.

1. Select a clip, an effect, an overlay or a sound, and go to the moment where the change begins.
2. Press ◆ beside the setting. That is the first mark.
3. Move the playhead and change the setting. That is the second mark, and **the graph opens by itself**.

In the graph, drag a mark to another moment or value. Drag its round handles to make the way softer or harder, or choose a ready-made one under **Curve**. Double-click the line for another mark.

**Zoom, X, Y and Z by hand:** choose **Add > Zoom and turn by hand (X, Y, Z)**. It moves, zooms, turns and tilts the picture, with real motion blur.

### Time remap

Select a clip and press **Speed ramp…** in the Inspector, or put marks on **Speed**. The voice keeps its pitch, and subtitles stay in sync. Below it:

- **Frame generation** makes the missing pictures of slow motion, so it stays smooth. **Make new pictures** follows what moves. **Mix two pictures** is quicker and softer. Very fast movement and things that cross each other can still show small mistakes.
- **Motion blur** blurs only what moves, along its way.

## Layers

**Layers** (Ctrl+2) shows everything over the video as one stack, and the sounds below it. The top row is in front.

- Drag a row up or down. Click the eye to turn it off, and the lock to protect it.
- **Normal** is the blend mode: how a layer lies on the picture below it. The bar beside it is how solid it is, or its volume.
- When an effect is selected, the next one you add lies on it, for the same time.

## Camera and nulls

These work as in Alight Motion and After Effects: layers get a depth, and a camera looks at them.

![A camera that goes around the picture, with its marks in the graph](docs/camera.png)

- **Camera:** choose **Add > Camera**, or the camera button in **Layers**. There are 16 ready-made moves, and one that stands still for your own marks. In the **Inspector** you change its place, angle, lens, focus, shake and motion blur.
- **Depth:** select an effect or overlay and move it nearer or farther under **In the room**. What is near moves more than what is far, and what is out of focus gets blurry. **Stays on the screen** keeps the camera from moving a layer. Subtitles always stay.
- **Null:** select a few layers and choose **Add > Null**. It is never seen in the video. Move, turn or resize it, and everything that follows it goes along. One null can follow another.
- A layer that follows a null shows ↳ and its name in **Layers**. Right-click a layer and choose **Follow** to change that.

## Fusion

**Fusion** (Ctrl+3) is for effects that you build yourself, from boxes with lines between them. The picture goes from **Video** to **Result**.

![A title made of boxes in Fusion](docs/fusion.png)

- Press **Start from a ready one**, or **New Fusion effect** for an empty one. Or select effects in **Layers** and press **Combine in Fusion**.
- **Add a box** (Enter) has all effects, and also text, colors, masks, green screen, your own pictures and clips, and sounds.
- Drag from the dot at the right of a box to another box to connect them. A **Mask** decides where a box does something, for example only on the person.
- Click a box to change it in the Inspector. Its settings can have marks too.
- **Save as my own…** keeps it for all videos, under **My own** with the other effects. Your own files are not kept in it.

## Downloads

Press **Download**, paste one or more links, press **Find videos**, choose a quality, then download. Only public videos work: no private videos, logins or copy-protected videos. **Only download videos you own or have permission to use.**

If downloads stop working, press **Update yt-dlp** in that window. YouTube and TikTok change often.

## Analysis

Select a file, open the **Analysis** tab, and press **Analyze**. It finds the words with their times, the scene changes and the silences. Click any of them to jump there. The bar under the video shows scenes as lines and silences in green.

- Everything happens on your PC. Only the speech model is downloaded, once.
- Results are saved, so the same video is never analyzed twice, even if you move or rename it.
- If the language is detected wrong, choose it below the results and press **Listen again**. Use **Tagalog or Taglish** for mixed speech.
- **Tools > PC check** shows which speech model suits your PC. You can pick another one.

## Auto Edit

Select a video and press **Auto Edit**. It removes silences, filler words and repeated sentences, and adds subtitles, zooms on important words, music and sound effects. Everything runs on your PC, with no account or AI key.

- **Shape:** **Reel 9:16** is vertical and follows the face. **Film 16:9** and **Film 2.39:1** (with black bars) are for a cinematic video.
- **Genre** gives the edit its feeling. See below.
- **Video effects** come on strong moments, and when something fits what you say: "snowing" brings snow. See below.
- **Overlays** show what you talk about: say "coffee" and coffee appears. See below.
- **Music and sound effects** come from your own folders. Choose them once under **Auto Effects**. Only use music you have permission to use.
- **Clean up the sound** takes away noise, evens out the voice, and makes the video about as loud as others online (-14 LUFS).
- **Let the AI keep the best parts** needs an AI service. See below.
- Undo takes the whole Auto Edit back in one step.
- If you run it again, it asks whether to keep what you changed by hand.
- **Tools > Names and words** is for names and words that are always written wrong.

## Genres

A genre sets the cut speed, zooms, transitions, colors, subtitles, music and sounds together. Press **Genre…** in Auto Edit, or Ctrl+G for a video that is edited already. There are 24:

- **Social:** Vlog, Hype Reel, Comedy, Motivational, Storytime, Paper Collage
- **Film:** Cinematic, Action, Horror, Romance, Drama, Documentary, Retro / VHS
- **Topics:** Travel, Food, Gaming, Sports, Fashion / Beauty, Music Video, Event / Wedding
- **Work and school:** Tutorial, Podcast / Interview, Product Ad, School Project

![The gallery of genres](docs/genres.png)

- Hold the mouse on a card to see it move. The star makes it a favorite.
- **Suggest a genre** shows the three that fit your video best, and why.
- **Try on my video** plays a few seconds of your own video in three genres side by side.
- **Intensity** makes it lighter or stronger, and you can mix two genres.
- **Save as my genre** makes a new card. From an edit, it saves how that edit looks now.
- **Paper Collage** turns a video of someone talking into a reel with torn paper: you are cut out and stand before the paper, the most important words become big titles, and what you count up ("first…, second…") becomes a list. It works best with one person, good light, and your head and shoulders in the picture.
- What you change by hand always wins. Another genre leaves locked edits alone, and saves a version first.
- Music that has a mood in its name or folder, such as `calm` or `dark`, is chosen for genres with that mood.

## Extras

All of this is in the menu **Extras**.

- **Shorts from a long video:** ForgeCut finds the 3 to 10 best moments, each with a title and the reason. Play them, choose, and press **Make reels**: you get finished reels, projects to change later, or both. It works in the background. Right-click a video in the resources to start here too.
- **Style templates:** save how your edit looks (genre, subtitles, colors, effects, music settings) and use it for other videos. A template is one small file that you can share.
- **The style of a reel you like:** choose a reel that you like. ForgeCut measures how fast it cuts, how often it zooms, where its subtitles are and what its colors are, and makes a template of that. Nothing of its pictures, words or music is kept.
- **My brand:** your logo and where it goes, your fonts and colors, an intro and an outro. Put it on an edit with one button, or turn on **My brand** in Auto Edit. After that it is an ordinary part of the edit, that you can move, trim or delete.
- **Titles, caption and hashtags:** three titles, a caption and hashtags in the language of the video, made on this PC. With an AI service connected, it can write them too.
- **Thumbnail:** the five clearest pictures of your edit. Choose one, write a few words, drag them where you want, and save a picture.
- **Many videos at once:** put videos in a queue and use one template for all of them. A broken file doesn't stop the others.

![The brand window](docs/brand.png)

## Effects

There are 302 effects, 46 transitions and 12 ready-made Fusion effects. Press **F**, or **Add > Effect > See them all…**

![All effects, tried on your own video](docs/effects.png)

- **Studio** has the kind of effects that After Effects is known for: turbulent bend, shock wave, little planet, page turn, on a ball or a column, flies apart, burns away, green screen. Light rays, star glow, movie light streaks, trails and long shadow are in the other groups.
- Every card shows the effect as a little film. On the right you see it on **your own video**, and it changes while you move the sliders. Hold the mouse on that picture to see your video without it.
- **Every effect has its own settings:** strength, speed, size, colors, text, direction, and how it comes and goes. Most can be only on the person, or only behind the person.
- **Save as my own…** keeps your settings as a new card under **My own**, for every video. The star makes a favorite.
- An effect is at the playhead, or over the whole video. On the timeline you move it and make it longer. Click it to change its sliders in the **Inspector**.
- Some effects have a point, such as a spotlight. Drag it on the preview.
- **Transitions** work the same way: **Add > Transition > See them all…**
- Quick flashing light can be dangerous for people with epilepsy. ForgeCut warns you when an effect flashes more than 3 times in a second.

## Documentaries

Give ForgeCut a text, a video or a sound, and it makes an explainer video of it: maps, charts, printed pictures, quotes and large words, with a voice, subtitles, music and small sounds. Choose **Tools > Documentary…** (Ctrl+M), or right-click a video or sound in the resources.

![A documentary made of a text](docs/documentary.png)

1. **Choose a template**, or leave it to chance. Then **paste a text**, or choose **A video or a sound**. You can also drop a file on the window. A text is read aloud by a voice on this PC. In a video with a speaker, the pictures come over the strongest sentences, and the speaker is seen in between.
2. Press **Make my documentary**. The page **Look** has the template, colors, maps and scenes, and **Extras** has the title, subtitles, your pictures, music and sounds. Every sentence becomes a scene: "from Manila to Acapulco" is a route on a map, "12% of the people" is 12 of 100 dots, and three years with numbers are a chart.
3. **Click a scene** on the right to show it in another way, change its words, or choose your own picture for it. **Make another one** gives other scenes for the same words.
4. Press **Put it on the timeline**. You see the agents build it scene by scene. Every map, page, chart, label, sound and subtitle is then a layer of its own.

### Templates

![The templates](docs/templates.png)

A template decides the colors, letters, maps, scenes, music, voice and shape. **8 of them come with ForgeCut:** Explainer, History, In numbers, A place, A life, How it works, Local news, and Kasaysayan in Tagalog. Each has an example text, so you can press **Make my documentary** at once and see how it works. The **Example text** button puts it in later, and Ctrl+Z brings your own text back.

- **Make your own:** change anything, also under **More of the look** (pages, maps, letters, and which scenes come more often or never). Then press **Save mine…** and give it a name. It is in the list from then on. Save it under the same name to change it.
- **Give it to others:** press **Choose…**, select it, and press **Save as a file…**. It is one small file, with its example text. It holds no pictures, videos or keys.
- **Add one from somebody:** press **Add from a file…**, or drop the file on the window. It holds only choices, so it can't run anything. A damaged or foreign file is refused.
- **Add one to ForgeCut itself,** for everyone who downloads it: put the file in `forgecut/documentary/templates`, and give it the same `id` as its file name, such as `"id": "travel"` in `travel.json`. It needs no code.

### Natural voices

The first time, press **Get the natural voices** below the voice. ForgeCut downloads them once (125 MB, from GitHub and PyPI), checks them, and then they work without internet. Until then, a voice of Windows reads the text.

### Good to know about documentaries

- **Nothing is sent anywhere.** The voice, the map of the world, the drawings, the music and the sounds are all on this drive, and no AI service is needed.
- **Choices:** 6 looks, your own color, 4 shapes, 10 voices and those of Windows, how fast they speak, 3 moods of music, and how much of a video is covered. ForgeCut makes the music and the sounds itself, so they are free to use.
- **Single parts** are under **Add > Part of a documentary**: 22 of them, for any video.
- **Pictures are drawings until you choose your own.** ForgeCut doesn't make photos. A picture in the project that is called like something that is said, such as `rice.jpg`, is used by itself.
- **Places, years and numbers are found by rules, not by an AI that understands the text.** So look at the scenes before you use them, and check the facts yourself.
- The voices speak English. For another language, record your own voice and choose **A video or a sound**, or choose **Nobody speaks**.

## Coding edits

A song becomes a video in which its words are typed as code, at the moment they are sung. Choose **Tools > Coding edit of a song…**, or right-click a song in the resources.

![A song typed as code](docs/coding.png)

1. Choose a song, or drop one on the window. ForgeCut listens to it: the words, the beat, and which part is the strongest.
2. Correct the words, or paste the right ones, and press **Fit to the song**. Then every word is typed when it is sung. This is the best way to a video that is in sync, because words in a song are often heard wrong.
3. Press **Make another one** until you like it. Each one has another programming language, colors, camera, background and lines. With the arrows you go back to an earlier one.
4. Choose where it goes (as a new video, after your video, over it, or instead of it) and press **Put it on the timeline**. You see the agents type it line by line.

- **What you choose stays, the rest is a surprise:** 12 languages such as Python, TypeScript and SQL, colors (also your own), how the camera moves, what is behind the code, the font, and sliders for how close, glow, blur, how much it feels the beat, and errors and menus.
- **Every line can be changed:** click it on the right to write other code, move it in time, or give it an error, a menu or a mark.
- It stays with the song when you cut, move or speed up the song. Select it on the timeline to open it again, or to make another one, in the **Inspector**.
- A song without words is typed on its beat.
- Use only music that you may use.

## Shapes

**Add > Shape** puts a rectangle, circle, star, arrow, line, speech bubble or another shape over your video. **Ready to use** has little animations made of them, such as a circle drawn around something, or a circle that becomes a star.

![Shapes](docs/shapes.png)

- **On the preview:** drag it, its corners or its sides. The round handle turns it. Hold **Shift** to keep its form, and **Alt** to change it from its middle. A line has a handle at each end.
- **Draw your own:** with **Draw with the pen…** you click for points and drag for bends. **Enter**, a double-click, or a click on the first point ends it, **Backspace** takes the last point away, and **Esc** stops. With **Draw freely…** you hold the mouse button and draw.
- **Change its points** (in the Inspector) works for every shape. Drag a point, click the line to add one, double-click a point to make it round or sharp, and right-click it for more.
- **In the Inspector:** one color, two colors or no fill, a line that is solid, dashed, dotted or drawn by hand, arrow tips, round corners, shadow, glow, and how it comes and goes.
- **Movement:** almost every setting can have marks, also width, height and corners. For a line that draws itself, put marks on **Drawn to**. With **Turns into**, one shape becomes another between two marks.
- **Your own picture or clip inside:** drop it on the shape in the preview, or choose **Your picture or clip** under **Filled with**.
- Shapes are effects, so they also work with **Layers**, blend modes, nulls, the camera and **Fusion**, and you can save your own.

## Titles, motion graphics and 3D

Choose **Add > Title**, **Motion graphic** or **3D**, or press **F** and pick the group. All of them move by themselves, and you change them in the **Inspector**: words, font, colors, size, place, speed.

![A chart, a name tag and 3D letters](docs/motion.png)

- **19 titles**, such as letters that jump, neon, a typed text, or a title through which you see the video.
- **33 motion graphics:** name tags, chat messages, counters, charts, lists, quotes, steps, a follow button, arrows, a place on a map, logo reveals and moving shapes. A chart needs one line for each bar, such as `Coffee 82 %`.
- **20 things in 3D:** thick letters and logos in gold, glass, chrome and other materials, a coin, bars, words that turn around the person, and your video on a cube, a phone, a ball or the walls of a room.
- **Your own 3D files:** import a GLB, GLTF, OBJ, STL or PLY file and drag it onto the timeline. FBX and Blender files have to be saved as GLB first. Models stand still in their own shape: movements stored in the file are not played.
- Everything can have marks, so you can turn or move it yourself, and it can be a part of a **Fusion** effect.

## Overlays

Auto Edit puts pictures of what is said over the video, beside the face and not over it.

- **Your own files come first.** ForgeCut uses a picture or clip that is named after the word, such as `coffee.jpg`. It looks in the project, and in a folder that you can choose under **Auto Effects**.
- **When you have none, it draws a stand-in.** Double-click it on the timeline or the preview to choose your own file. One file also replaces the other stand-ins of the same thing.
- You can also drop a picture on the timeline or the preview, on a stand-in to replace it.
- Select an overlay to drag it, make it larger with a corner, or change it in the **Inspector**. There are 11 looks (such as a polaroid, a phone or neon), 15 ways to come and go, and 12 ways to move while it is there, each with sliders.
- **Edits > Problems** lists the stand-ins that are left. You can keep them: they are exported like any other picture.
- It knows the names of common things in English and Tagalog. Quiet genres such as Horror, Drama and Cinematic have no overlays.

## The agents

While an edit is made, you see the agents work on the timeline. That goes for Auto Edit, edits of the AI, coding edits and documentaries. **Pause**, **Stop**, **Skip** and the speed are on the left. You can work at the same time: they leave alone what you change. **Agents** in the menu turns this off or makes it calmer. **Replay** shows it again and can save it as a video.

## AI (optional)

**Tools > AI settings** connects Claude, OpenAI, Gemini, OpenRouter or your own service with an API key. The service can charge you for this. The key is kept in the Windows Credential Manager, never in a project or the log.

Then open **Chat** and write what you want, such as "Remove the part about the weather". The words of your video, the words on your titles and graphics and the list of your edits are sent to that service, and small pictures only if you turn that on. The video, its sound and file names are never sent. Locked edits stay as they are unless you allow it.

## Timeline

- **Clips:** drag to move them, drag an edge to trim. Hold Alt to turn snapping off for a moment.
- **Removed parts** are the striped marks between clips. Click one to see it, double-click to bring it back, or drag it to bring back only a bit.
- **Several clips:** Ctrl+click or Shift+click.
- **Tracks:** the buttons beside a track hide, mute or lock it. A hidden or muted track is also left out of the exported video.
- **Subtitles:** double-click one to fix its text. The **Subtitles** tab also changes the time and the look, splits, merges, and finds and replaces a word everywhere.

- **Zooms, effects, transitions, paper graphics, music and sound effects:** press **Add**, or drag a sound from the resources. Select one to change it in the **Inspector**.
- **Paper graphics:** in the **Inspector** you change the words, when they appear, the font and the colors. **Lay the paper in another way** gives another arrangement of it.
- **Important words** in the Small words style: select a subtitle, and press the star beside a word to give it the color.
- **Colors:** press **Add**, then **Color look**. It is for the whole video. For one clip, select it and press **Colors of this clip** in the **Inspector**. You can also add your own look from a `.cube` file.
- **Where it zooms, and the frame of a reel:** select it, then drag on the preview.
- The **Edits** tab lists every edit. Turn off, lock or delete them there, one by one or a whole type at once. It also has **Problems** and saved **Versions**.

ForgeCut keeps a copy of unsaved work every minute. If it stops unexpectedly, it offers that work the next time you start it.

## Export

Press **Export** and choose what it is for: **Same as my edit**, **TikTok, Reels and Shorts**, **YouTube 1080p**, **YouTube 4K**, or **Custom** with your own size, frame rate and quality. You can export all of it, or only a part. ForgeCut looks for problems first, checks the free space, and shows how long it takes. The video is saved as an MP4. Subtitles can be on the video, in a separate `.srt` file, or both. Your graphics card is used when it works, and otherwise the processor.

## Good to know

- Your original videos are never changed. A `.forgecut` project only points to them.
- The maps are made with free data of [Natural Earth](https://www.naturalearthdata.com). The voices are [Kokoro](https://github.com/thewh1teagle/kokoro-onnx) (Apache 2.0) with [eSpeak NG](https://github.com/espeak-ng/espeak-ng) (GPL 3). They are not a part of ForgeCut: the button **Get the natural voices** puts them in `data/models/voice`.
- Settings, preview copies, speech models, analysis results, your own effects, genres and templates, what is always in your resources, unsaved work and the log are in the `data` folder here. Deleting it only resets the app.

## Tests

```powershell
.venv\Scripts\python -m pytest
```
