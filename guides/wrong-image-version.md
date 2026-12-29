# Wrong image version

## What you see

A release does not finish. The new pod never starts. Customers may notice nothing while the old pod keeps running.

## How to confirm

- Events show `ErrImagePull` or `ImagePullBackOff`.
- The image name or tag does not exist, often because of a typing mistake.
- There is no log, because the program never ran.

## How to fix

Roll back to the previous image version.

## Easily confused with

Missing setting: there the image starts, writes a log and then stops.
