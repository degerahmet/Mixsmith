import type { ChosenFile } from "../../api/imports";

/** Files of a picker. A folder picker also tells where each file is inside the folder. */
export function fromPicker(files: FileList | null): ChosenFile[] {
  return Array.from(files ?? []).map((file) => ({
    path: file.webkitRelativePath || file.name,
    file,
  }));
}

function readEntries(reader: FileSystemDirectoryReader): Promise<FileSystemEntry[]> {
  return new Promise((resolve, reject) => reader.readEntries(resolve, reject));
}

async function walk(entry: FileSystemEntry, found: ChosenFile[]): Promise<void> {
  if (entry.isFile) {
    const file = await new Promise<File>((resolve, reject) =>
      (entry as FileSystemFileEntry).file(resolve, reject),
    );
    found.push({ path: entry.fullPath.replace(/^\//, ""), file });
    return;
  }
  const reader = (entry as FileSystemDirectoryEntry).createReader();
  // A reader returns a folder in portions until it returns none.
  for (;;) {
    const entries = await readEntries(reader);
    if (entries.length === 0) return;
    for (const child of entries) await walk(child, found);
  }
}

/** Dropped files, with the contents of dropped folders. */
export async function fromDrop(data: DataTransfer): Promise<ChosenFile[]> {
  // Entries are only readable before the first await.
  const entries = Array.from(data.items)
    .map((item) => item.webkitGetAsEntry?.() ?? null)
    .filter((entry) => entry !== null);
  if (entries.length === 0) return fromPicker(data.files);
  const found: ChosenFile[] = [];
  for (const entry of entries) await walk(entry, found);
  return found;
}
