# claude_fat_restore

Gets deleted WAV recordings back from a FAT32 card or microphone, with their own names.

On Christmas Day 2026 a clean-up script emptied the wrong microphone while it was still being copied. Five recordings, two hours of sound, were gone. This brought them back.

## Use

Stop recording on the card first: anything new can overwrite what you want back. Then make an image and work from that. On a Mac, with the number that `diskutil list external` gives you:

```sh
sudo dd if=/dev/rdisk4 bs=4m status=progress > mic.img
./restore_wavs_from_fat32.py mic.img                    # what can still be found
./restore_wavs_from_fat32.py mic.img --out restored     # write it to a new directory
./restore_wavs_from_fat32.py mic.img --compare backup   # check it against copies you still have
./check_wavs.py restored                                # see whether the recordings are whole
```

The image is only read. Python 3 is all it needs.

`check_wavs.py` is of use on its own too: it names every recording in a directory that is empty, cut short, or holds something that cannot be sound.

## Why it works

Deleting a file on FAT32 wipes the first byte of its directory entry and the list of its clusters. The long name, the size and the first cluster stay. A recorder writes a file in one go, so the rest follows from there.

Unless small files were in the way at the time. If those have been deleted too, nothing on the card says where they were, but their bytes do. The top byte of a 32-bit float sample from a microphone is one of 42 values out of 256. Text, tables and padding use the others. Clusters like that are left out, and then the recording has to end exactly where the next one starts.

## Limits

- FAT32 only. Cards over 32 GB are usually exFAT.
- A recording that has lost its start is listed, not restored.
- Only 32-bit float recordings are checked for small files in the way. Others are taken as one piece.
- Digital silence, exact zeros, does not count as sound. A muted recording is refused or comes out wrong.

## Test

```sh
./test_restore.py
```

This builds a small FAT32 volume with generated sound, deletes the recordings and gets them back. There are no real recordings in here.
