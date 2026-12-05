# Phosphor Icons

`microphone-fill.svg` and `pencil-simple-fill.svg` come unmodified from
[`@phosphor-icons/core`](https://github.com/phosphor-icons/core) 2.1.1 (MIT, see `LICENSE`).
`../microphone.png` and `../pencil.png` are rendered from them:

```sh
rsvg-convert -w 512 -h 512 assets/phosphor/microphone-fill.svg -o assets/microphone.png
rsvg-convert -w 512 -h 512 assets/phosphor/pencil-simple-fill.svg -o assets/pencil.png
```

They replace upstream icons whose source and licence were never recorded.
