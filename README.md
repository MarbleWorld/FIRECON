# Firecon Westwide Viewer V6

Standalone desktop-backed geospatial viewer and analysis studio. No V1–V5 installation required. No Firecon data are bundled; the included test constructs temporary isolated fixtures only.

## Quick start (Windows)

1. Stop an older Firecon server if it is using port 8000.
2. Extract the complete ZIP and double-click `start_server.bat`.
3. Open http://127.0.0.1:8000. Keep the server window open.

Default input folder:

```
C:\Users\magst\OneDrive\Pictures\Desktop\FIRECON
```

The server recognizes `Firecon_Westwide_YYYYMMDD.tif`, including `Firecon_Westwide_20261029.tif`. All matching dates are discovered. Keep adding daily TIFFs to the folder. The viewer opens the newest published date by default. Use the date slider, date selector or Older/Newer buttons to browse the archive; selecting a date turns off Follow latest. Re-enable Follow latest to return to the latest ready date. Analysis geometry is retained across dates, but results are cleared and must be rerun for the selected date. Square exports use the selected date. Prefer writing new files to a temporary name then moving/renaming the finished file into the folder. OneDrive files must be locally available (Always keep on this device is recommended). Removing a source removes that date from the published catalog.

The background publisher processes new/revised rasters newest first after the 30-second stability check. Each date is published only after its display pyramid and default map tiles through zoom 7 are complete. Older prepared dates remain usable while new files are prepared. The viewer polls every 15 seconds. It never triggers pyramid generation. The same persistent cache at `%LOCALAPPDATA%\Firecon\WestwideCache` is used by V4, V5 and V6, so existing compatible pyramids and publication records are reused without rebuilding. Higher zoom levels and custom styles are rendered from the optimized pyramid as needed. Keep the cache and original sources; monitor disk space, as storage grows with dates. First preparation of each new raster takes time. No full archive download occurs when the viewer opens.

## Analysis studio

- Polygon: click arbitrary vertices and click the first vertex to finish. Rectangle: click and drag. Both analyze cell centers in the selected geometry, projected into the native raster CRS.
- Transect: click a sequence of line vertices, click the last vertex to finish, then Run analysis. The profile follows the drawn line and samples at evenly spaced geodesic distances, with up to 1,000 native-pixel samples; repeated cells are possible.
- Multi-point: click up to 500 locations, then Run analysis. Pixel inspect reads one original raster cell at a time.
- Run analysis: choose the numerical threshold (default 70, exploratory only), then run. Outputs mean, median, min/max, standard deviation (population), range, P05/P10/P25/P75/P90/P95, IQR, valid counts, fraction at or above threshold, coverage, and a 24-bin histogram. Region reports include geometric area/perimeter and representative min/max locations shown on the map. Transects report length, sample spacing, and a profile chart; points and transects include sample values. Export report CSV, sample CSV or selected geometry GeoJSON.
- Source band 1 is read with scale/offset applied; masked and non-finite values are excluded. Region windows above 4 million native pixels use a reduced nearest-neighbor grid, explicitly labeled approximate. Region valid percentage is relative to the raster-overlapping selected grid, not total geographic area. Exceedance represents a cell/sample fraction, not area-weighted proportion. No operational meaning is assigned to threshold 70 or to any colors. Area/perimeter use WGS84 geodesic calculations. The ordinary Run analysis report is for the selected daily observation. Use Run time series for a multi-date report.

## V6 temporal map lab

The date slider indexes **published observations** (not every calendar day); dragging previews a date and releasing loads its daily map. The period selectors are independent of the slider. Choose a product and press **Apply map product**. Daily map appearance controls affect the daily product; the temporal controls specify a separate color range. The shared opacity applies to both. Switching daily dates returns to the daily map; the selected analysis geometry is retained. Use `End = selected day` to set the temporal end date, or `All dates` to select the archive. Applied temporal products are fixed snapshots of the selected period; reapply to include newly published dates.

| Product | Computation |
|---|---|
| Change | End minus start; both endpoint values must be valid; positive means increasing Firecon. |
| Period mean | Arithmetic mean of valid daily values. |
| Temporal variability | Population standard deviation over valid daily values; at least two required. |
| Threshold persistence | 100 × number of valid daily observations at or above threshold / number of valid daily observations. |
| 7-, 14-, 30-day rolling means | Mean of available observations in the inclusive calendar window ending on the chosen end date. Start selector is ignored for rolling maps. |

All map products use spatially aligned Web Mercator tile grids sampled from existing display pyramids. They are **display-resolution estimates**, not native-resolution analytical raster products. Values can differ across zoom levels; no temporal raster is written to the source folder. Scale and offset are applied individually. Missing pixels are excluded; minimum coverage (default 50%) is the required percentage of published observations in the applied window, not percentage of calendar days. Missing calendar dates are never interpolated or treated as zero. Thresholds are user-defined, not operational danger classifications. The UI reports the actual number of published observations and calendar span. Change requires two distinct published endpoints, and other maps accept up to 90 published dates per request. An incomplete rolling window uses available dates and reports their count. Source units must agree; comparable source semantics and calibrations are assumed.

Temporal map tiles are generated on demand from already-prepared pyramids and saved in the same bounded dynamic disk cache. Identical requests reuse the cache across users and restarts (reapply the layer after a restart). Cache keys include source revisions and configuration. First computation can be slower for long windows, but it never rebuilds a daily raster pyramid. Temporal tile rendering is limited to three concurrent computations. The daily default tiles remain permanently precomputed as before. The dynamic tile budget is shared with non-default daily styles and can evict old temporal tiles; the original daily pyramids and prepublished default tiles are retained. 

## V6 regional time series

Draw a polygon or rectangle, a transect, or multiple points. Set the period start/end, and the analysis threshold in the Analysis studio, then press **Run time series**. The viewer requests one day at a time (up to 366 published dates) and shows progress. The original rasters are used for this analysis, with the existing region sampling limits, transect samples and native point reads. Statistics include daily mean, median, P05/P10/P25/P75/P90/P95, min/max, spatial standard deviation, threshold exceedance, valid fraction and counts. Chart metrics are selectable, and the mean plot includes P10–P90 spatial variability (not a confidence interval). The summary shows the mean of available daily means and change between the first and last days with valid data. CSV export contains all analyzed dates, threshold, units, source revisions and sampling flags. Missing dates/values are not imputed; the line chart breaks at missing dates. Dates with different raster grids or coverage may have different sampled cell sets; this is not a matched-pixel temporal statistic. Native-scale polygon reports may take time, especially for large regions or long archives. One series request runs at a time on the server; retry if another user is actively running a batch.

**Daily data tools remain daily.** Pixel inspection, Run analysis, geometry exports, and square TIFF downloads refer to the selected observation date even when a temporal overlay is visible. Temporal derived GeoTIFF export is not included.

## Square-only GeoTIFF download

Set the square side in kilometers and click **Pick square center**, then click the map. The cyan outline shows the export footprint; change side length to update it. Click **Download square TIFF**. This is independent of polygon/line analysis. The output is a georeferenced, one-band, square GeoTIFF in a local azimuthal equidistant metric CRS centered on the chosen point. It has equal horizontal and vertical pixel dimensions, and the output grid spans exactly the requested side length in that projection. Resolution approximates the local native pixel spacing, adjusted to yield a whole number of pixels. It uses nearest-neighbor reprojection of source values (not display pixels) with source scale/offset applied, Float64 output, NaN NoData, and DEFLATE compression. No interpolation of values is intended, but source grid alignment is not preserved and cells can repeat or be skipped during reprojection. Square side is 0.01–500 km, subject to a 16 million output pixel cap; the preview indicates whether a square is downloadable. Regions outside data extent contain NoData. Export may take time.

## GitHub Pages and remote access

Upload the *contents* of the extracted `Firecon-Westwide-Viewer` folder to your repository (so `docs/index.html` is at the repository root’s `docs` path). In Settings → Pages select Deploy from a branch, then `main` and `/docs`, and Save. `docs/.nojekyll` is included. No build step or Node installation is required. The static frontend cannot execute the desktop Python API. Set `window.FIRECON_CONFIG.api` in `docs/config.js` to your desktop HTTPS endpoint, or enter the endpoint in the viewer. No secret belongs in config.js. On your desktop, for private authorized remote access, configure Tailscale and use `tailscale serve --bg http://127.0.0.1:8000` with the server running. Remote clients must have authorized access to that endpoint and their browsers must permit access to the private network. Alternatively, open the same-origin viewer directly at the private HTTPS URL. If using a different GitHub organization/user, set `FIRECON_ORIGINS` before starting the API to the exact allowed origins. The API supports GET and POST analysis requests and CORS for the configured frontend. Do not expose the server publicly without authorization, access controls and rate limiting. GitHub Pages alone does not make desktop raster data accessible, and the desktop must stay on.

## Settings and tests

The batch file creates a local Python virtual environment and installs dependencies. For updates to an existing V6 folder, use `server\.venv\Scripts\python.exe -m pip install -r server\requirements.txt` from the project root. Settings can be overridden with environment variables (`FIRECON_DIR`, `FIRECON_CACHE`, `FIRECON_DISPLAY_MAX_DIM`, `FIRECON_PREWARM_ZOOM`, `FIRECON_DEFAULT_MIN`, `FIRECON_DEFAULT_MAX`, `FIRECON_SCAN_SECONDS`, `FIRECON_SETTLE_SECONDS`, `FIRECON_ORIGINS`). Defaults: display max dimension 16,384, display range 0–100, zoom 7 precompute. No original TIFF is modified. Python test requires `httpx` (development-only); run `python -m pip install httpx` and then `python test_v5.py` and `python test_v6.py` in `server/`. Controlled backend tests (including all seven temporal map modes, NoData/coverage, source-revision invalidation, tile cache reuse, all three time-series geometries and V5 regressions) and Node JavaScript syntax checks passed. Actual Westwide TIFF, Windows deployment, full browser interaction, and internet performance remain untested here.
