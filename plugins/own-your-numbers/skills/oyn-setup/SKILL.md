---
name: oyn-setup
description: Set up the Own Your Numbers folder on the student's computer, ready for their first monthly review. Use in Claude Code (the Code tab) when the student says "set up my Own Your Numbers Agent," or when the open folder has no my-documents folder yet. Safe to run again: it never replaces a file that's already there. Not for a regular chat, which needs no folder.
---

# Set up the folder

If this is your first reply in the chat, load the **oyn-agent** skill first. Your reply starts with its opening message, word for word, without its last question. Then say what you set up, and stop: the review comes in the next reply, when they ask for it. (When both went in one reply, the opening got lost.)

Do the technical parts yourself. Say what you did in plain words, never as a script message.

1. **Make the folder.** Run `python3 scripts/setup_folder.py --folder "FOLDER"` from this skill's folder, with the full path of the folder that's open. If `python3` isn't there, try `python`, then `py`.
   - It makes `my-documents` (reports, history, dashboards, practice), `knowledge`, `CLAUDE.md`, and a small settings file that keeps the plugin up to date.
   - It never replaces or deletes anything. Read what it prints.
2. **If it says "Stopped. Nothing was made,"** do what it says. If it says it couldn't finish, tell them what it printed; once that's fixed, it's safe to run again.
   - **The folder has other files in it:** ask "This folder already has other things in it. Want to use it anyway, or make a new empty folder for Own Your Numbers?" Suggest the new folder. Only on a yes to this one, run it again with `--use-this-folder`. For a new one, they make it, open it in the Code tab, and paste the setup prompt there.
   - **The first kit is here:** its old skills and guides have to come out first. Take them through "Switching from the first kit" in their setup guide, one step at a time. They delete the old files, or you do it on a yes that names each one. Never touch `my-documents`.
3. **If the computer has no Python,** don't walk them through installing it. Say: "Your computer is missing a tool I need here. The regular Claude chat has it built in, so let's use that instead." Tell them to turn on **Create and edit files** in Settings, Capabilities, start a new regular chat (not in the Code tab, not incognito), and paste this:

   ```
   Be my Own Your Numbers Agent in this chat.
   1. Get your files: git clone https://github.com/Moonstone-team/own-your-numbers
   2. Read the oyn-agent SKILL.md in there and follow it.
   3. Say your opening message, word for word. Then tell me my agent is ready, and wait for me.
   Do the technical parts yourself. If something stops you, tell me exactly what it was.
   ```

   When it says hello and that their agent is ready, they're set up. They attach their report there and type **Start my monthly review.** Tell them that each month they start a new regular chat, paste this same prompt, and attach the new report and the three history files from last time.
4. **The course reference.** Skip this if you already told them it's missing. If `knowledge/04-course-reference.md` isn't there, say: "One file comes from your course: 04-course-reference.md. Download it and put it in the knowledge folder. You can do that later. Your reviews work without it."
5. **Say it's installed, point them to their own numbers, then wait.** "Your agent is installed, and your folder is ready.

   Next is your first review, with one of your own properties. Put your report, a profit and loss by month for that property, in the `my-documents/reports` folder. If it doesn't show principal, add your mortgage statement. Then type **Start my monthly review.**

   Don't have your report yet? Type **Run the sample review** to see an example."

   Never lead with the example. If the folder isn't made yet, or step 2 or 3 stopped you, don't say it's installed: say what's left.
6. **When they start their review in this same chat,** run it with the **oyn-monthly-review** skill from the place the plugin was installed. They don't need a new chat. The first time, remind them in one line: if they haven't yet, turn off "Help improve our AI models" (Settings, Privacy) and pause memory.
7. **If they ask for the example,** run the sample review with the same skill. The check is the **six findings**. For your own check only, net cash flow is ($979) for the year: don't give the student that number as something to look for. If you get something else, say so plainly. Afterwards, tell them to start a new chat in this folder for their own review, so the made-up numbers stay out of theirs.
