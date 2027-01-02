# Git

**You see the branches and the history of your project, and you move between branches without leaving Banco.**

The window is in «View › Git», or Cmd/Ctrl + 9. The branches are on the left, the history on the right, and under it the commit you choose. On a narrow page the branches are in a menu above the history. The branches, and what you do with them, belong to the project folder: a task works on a copy of its own, where the window shows only the history. There the «Git» menu says that branches, merges and stashes are made from the project folder.

![The branches, the history and one commit](../git-window.png)

## Move to another branch

1. Click a branch. The history shows its commits, and you have not moved yet.
2. Press «Switch to», followed by its name, under the list, or double-click the branch.

The changes you have not committed come with you, and Banco says so. If the other branch would overwrite them, git refuses and nothing moves: press «Stash…» in the message, put them aside, and try again.

The branches are under two titles, «Local» and «Remotes», and in the column on the left a click on a title folds it: the one you are on and the one you chose stay in sight. «Fetch» asks the remote what is new. When you switch to a branch of the remote that is not on this computer yet, Banco makes a local copy that follows it.

When something cannot be done on a branch, its command stays in its place, off, with the reason. It happens, for example, with `team/main` when you already have a `main` that follows `origin/main`: to work on it press «New branch from here», under the reason, and give it another name.

## Start a new branch

1. Press «New branch…» to start from where you are. To start from another place, choose «New branch from here» in the menu of a branch or of a commit.
2. Write the name and press «Create».

You are on the new branch at once. A branch that has no commits yet is at the top of «Local», with the words «no commits yet».

## Take and send commits

The buttons are above the branches when the project has a remote.

- «Fetch» asks the remote for news, and changes none of your files.
- «Pull» brings the news into your branch. The number says how many commits are waiting. When you and the remote both have new commits, there are two buttons: «Pull with merge» joins them with one more commit, «Pull with rebase» writes yours again after the others.
- «Push» sends your commits. Banco never forces a push: if the remote refuses, pull first.

In a task, «Push» is in the commit window and sends the branch its copy is on. It is there when the project has a remote.

## Bring one branch into another

1. Switch to the branch that receives.
2. In the three dots of the other branch choose «Merge into», followed by the name of your branch. «Merge…» in the «Git» menu opens the same list.

For the work of a task there is a shorter way. After the commit press «Merge into…» in the commit window: Banco opens the project folder with the branch of the task already chosen, and nothing is merged until you press «Merge into» there.

At the end a notice at the top of the page says «Merged into», followed by the name of your branch, or «Nothing to merge» when your branch already had those commits. It leaves by itself after about ten seconds. If the last commit of the task did not arrive, because the agent works on another branch in its copy, the notice says where that commit is, and stays until you close it.

«Rebase … onto this», in the same menu, writes the commits of your branch again on top of the other one. Banco asks first, because it cannot take this back. Do not do it with commits that others already have.

If the two branches changed the same lines, git stops and a bar lists the files. In each one choose «Use this», or «Use both, one after the other». A picture, or a file that one of the two branches deleted, has no lines to choose from: there you press «Use the version of», followed by the name of your branch, or «Delete the file». When nothing is left to resolve, press «Continue merge». «Abort merge…» takes the branch back to how it was.

## Find a commit

Write some words of the message, or at least seven characters of the hash, in the field at the top and press Enter. For the history of one file, right-click it and choose «File history».

Each commit shows its branch and up to two tags. A number such as «+3» counts the other names: open the commit to read them all. Esc, or «Back to the history», closes it and goes back to its row: under the code the list takes the whole width again.

## Read the lines of the branches

The lines beside the commits show where a branch leaves and where it comes back.

- A blue line with full dots is what your branch has. If you chose another branch on the left, it is what that one has.
- A grey line with empty dots is everything else.
- A dot without a line is a commit of a branch that has no room: twelve lines fit side by side.

The titles come first. In a narrow list the author goes away, and you read it in the open commit; in a narrower one the lines go too. They are not there either with a search or in the history of a file, because some commits are missing and a line would not be true.

## Do something with a commit

Right-click the commit, or press «Actions» beside its hash.

![The menu of a commit](../git-commit-menu.png)

- «Copy hash» copies its full hash.
- «New branch from here» starts a branch from that commit.
- «Switch to», followed by the name of a branch, is there when a branch ends at that commit and you can switch to it. When you cannot, the menu of the branch says why.
- «Cherry-pick» makes the same change again on your branch, in a new commit.
- «Revert» makes a new commit that takes the change away. The old one stays in the history.

The last two ask before they start, and are not there for a merge commit.

## Put changes aside

1. Press «Stash…», write what they are and press «Stash the changes». The files go back to the last commit, so on a branch without commits the button is off.
2. To have them back, open «Stash…» again. Click a line to read what is inside, then press «Pop».

«Delete» throws a stash away for good, so Banco asks first.

## When you are on no branch

This happens when somebody opens a single commit from the terminal. The commits you make there belong to no branch. If you leave, Banco says how many would disappear from the history: press «New branch from here» to keep them, or «Switch anyway» to lose them.

When you delete a task whose copy is on no branch, its commits are not lost. If no branch or tag has them already, Banco gives them a new branch, with the name of the branch of the task and the first characters of the commit: for example `task/rounding-3f2a1-9c41d07b`. If that name is taken, a number follows it. If git cannot make that branch, Banco does not delete the task and says why. The changes you have not committed go away with the copy.

## What Banco does not do

- It does not force a push.
- It does not create or delete tags, and it does not list them apart: you see them on their commits.
- It does not delete a branch on the remote. «Delete» removes your copy, and asks again when its commits are not in the branch you are on.
- It does not tell you that a folder may not be read, as a data folder that a container creates as root: what changed inside is missing from «Commit», with no word. To see it: `chmod 0` a folder of the project that `.gitignore` does not name, change nothing else, and open «Commit».
