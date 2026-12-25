// evrakci-reader: Tesseract kept loaded, reading one page image after another.
//
//     evrakci-reader LANGUAGE [TESSDATA_DIR]
//
// Starting tesseract and loading the language data takes about as long as reading a value, so
// Evrakci keeps one of these for each page it reads at once. A request on stdin is a line
// "FORMAT PSM DPI WIDTH HEIGHT CHANNELS" (format: tsv or hocr; channels: 1 grey, 3 RGB) and then
// the raw pixels, row by row. The answer on stdout is a line "ok BYTES" and that many bytes of
// what `tesseract --dpi DPI --psm PSM ... FORMAT` gives for the page (without the headings of
// the table, or what stands around the page in an hOCR file), or the line "failed". Every page
// is read as by a freshly started tesseract. It ends when stdin does.
#include <leptonica/allheaders.h>
#include <tesseract/baseapi.h>

#include <cstdio>
#include <cstring>
#include <memory>
#include <string>
#include <vector>

#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#include <windows.h>
#endif

namespace {

struct FreePix {
  void operator()(Pix *pix) const { pixDestroy(&pix); }
};

std::unique_ptr<Pix, FreePix> readPixels(int width, int height, int channels) {
  std::unique_ptr<Pix, FreePix> pix(pixCreate(width, height, channels == 1 ? 8 : 32));
  std::vector<unsigned char> row(static_cast<size_t>(width) * channels);
  if (!pix) {
    return nullptr;
  }
  for (int y = 0; y < height; ++y) {
    if (fread(row.data(), 1, row.size(), stdin) != row.size()) {
      return nullptr;
    }
    l_uint32 *line = pixGetData(pix.get()) + static_cast<size_t>(y) * pixGetWpl(pix.get());
    for (int x = 0; x < width; ++x) {
      if (channels == 1) {
        SET_DATA_BYTE(line, x, row[x]);
      } else {
        composeRGBPixel(row[3 * x], row[3 * x + 1], row[3 * x + 2], line + x);
      }
    }
  }
  return pix;
}

#ifdef _WIN32
// Windows 11 may keep the work of a hidden or minimised window on the slow cores at a low
// speed. A pile that is being read is waited for: ask for full speed (refused: no harm).
void askForFullSpeed() {
  PROCESS_POWER_THROTTLING_STATE state = {};
  state.Version = PROCESS_POWER_THROTTLING_CURRENT_VERSION;
  state.ControlMask = PROCESS_POWER_THROTTLING_EXECUTION_SPEED;
  state.StateMask = 0;
  SetProcessInformation(GetCurrentProcess(), ProcessPowerThrottling, &state, sizeof state);
}
#endif

}  // namespace

int main(int argc, char **argv) {
  if (argc < 2) {
    fprintf(stderr, "evrakci-reader LANGUAGE [TESSDATA_DIR]\n");
    return 2;
  }
#ifdef _WIN32
  askForFullSpeed();
  _setmode(_fileno(stdin), _O_BINARY);
  _setmode(_fileno(stdout), _O_BINARY);
#endif
  tesseract::TessBaseAPI api;
  if (api.Init(argc > 2 ? argv[2] : nullptr, argv[1], tesseract::OEM_DEFAULT) != 0) {
    return 3;
  }
  char request[80];
  while (fgets(request, sizeof request, stdin)) {
    char format[5];
    int psm, dpi, width, height, channels;
    if (sscanf(request, "%4s %d %d %d %d %d", format, &psm, &dpi, &width, &height,
               &channels) != 6 ||
        (strcmp(format, "tsv") != 0 && strcmp(format, "hocr") != 0) || psm < 0 || psm >= tesseract::PSM_COUNT || width < 1 || height < 1 ||
        (channels != 1 && channels != 3)) {
      return 4;
    }
    const auto pix = readPixels(width, height, channels);
    if (!pix) {
      return 5;
    }
    api.SetVariable("user_defined_dpi", std::to_string(dpi).c_str());
    api.SetPageSegMode(static_cast<tesseract::PageSegMode>(psm));
    api.SetImage(pix.get());
    std::unique_ptr<const char[]> answer;
    if (api.Recognize(nullptr) >= 0) {
      answer.reset(format[0] == 't' ? api.GetTSVText(0) : api.GetHOCRText(0));
    }
    if (answer) {
      const size_t size = strlen(answer.get());
      printf("ok %zu\n", size);
      fwrite(answer.get(), 1, size, stdout);
    } else {
      puts("failed");
    }
    fflush(stdout);
    api.Clear();
    api.ClearAdaptiveClassifier();  // what this page taught must not change how the next reads
  }
  return 0;
}
