# Add to Wardrobe

A virtual try-on studio that runs entirely on your own PC. Upload one full-body
photo, clip clothes from shopping sites, and see them on you.

## Start

Double-click `start_studio.bat`. It starts both services, opens
<http://127.0.0.1:8000>, and stops everything when you close its window. The light
at the top of the page turns green when the AI is ready.

The first start on a new PC downloads about 5.6 GB of models. After that the
studio works offline, apart from its web fonts and clipping from stores.

## Browser extension

1. Open `chrome://extensions` (or `edge://extensions`, `brave://extensions`).
2. Turn on **Developer mode**, choose **Load unpacked**, and pick the `extension` folder.
3. On a product page press **Add to Wardrobe**. A drawer shows the photo, type,
   title and price; change anything that looks wrong, then save. On stores without
   the button, use the extension's toolbar icon.

After updating the project, press the reload icon on the extension's card.

## Getting good results

- **Your photo:** facing the camera, head to shoes in frame, plain fitted clothes,
  hair and bag clear of your outfit.
- **The garment:** pick the photo that shows all of it, front-on. Flat-lay or
  standing models work best. Seated poses and draped dupattas are the hardest.
- **Type matters:** set Top, Bottom or Full on the card if it was guessed wrong.
- Not happy? **Another take** makes the same look again with a different result.
- **Small photos** (thumbnails) are refused: there is no fabric detail to copy.

## Outfits and the GPU

- A top and a bottom are worn together; a full outfit replaces both. Swapping one
  piece keeps the other, and taking a piece off never uses the GPU.
- Try-ons run one at a time, at full speed. There is no temperature limit in the
  app; only the graphics driver's own protection applies. Keep the vents clear.
- Only CatVTON uses the GPU. Cut-outs, body parsing and type detection use the CPU.

## Project layout

| Folder | What it does |
|---|---|
| `backend/` | Web app and API (port 8000): wardrobe, lookbook, try-on queue |
| `backend/storage/`, `backend/wardrobe.db` | Your photos, garments, looks and database |
| `gpu_worker/` | AI service (port 8001): garment parsing, masks, CatVTON |
| `gpu_worker/CatVTON/` | Third-party model code, unmodified |
| `frontend/` | The studio page |
| `extension/` | Browser clipper |
| `logs/` | Output of the last run, for troubleshooting |

Deleting a garment or look removes it from the app but leaves its image file in
`backend/storage/`.

## Setup on a new PC

Needs Windows, Python 3.12 and an NVIDIA GPU with 8 GB of memory.

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## For developers

- Tests (no GPU needed): `.venv\Scripts\python.exe -m unittest discover backend`
- `VTON_DATA_DIR` points the backend at a copy of your data; `VTON_PORT` changes its port.
- Raise `ENGINE_VERSION` in `backend/config.py` after changing masks or inference
  settings, otherwise earlier renders are reused.

## Licences

CatVTON is CC BY-NC-SA 4.0 and the FASHN human parser uses NVIDIA's SegFormer
licence. Both restrict commercial use, so treat this as a personal project.
