import TinyH264 from "./TinyH264.js";
import TinyH264Decoder from "./TinyH264Decoder.js";

let decoder = null;

TinyH264().then(function (module) {
  decoder = new TinyH264Decoder(module, function (picture, width, height) {
    self.postMessage({
      type: "pic",
      width: width,
      height: height,
      data: picture.buffer,
    }, [picture.buffer]);
  });
  self.postMessage({ type: "ready" });
}).catch(function (error) {
  self.postMessage({ type: "error", message: String(error) });
});

self.onmessage = function (event) {
  if (!decoder) {
    return;
  }
  const bytes = new Uint8Array(event.data);
  const code = decoder.decode(bytes);
  if (code >= TinyH264Decoder.ERROR) {
    self.postMessage({ type: "error", code: code });
  }
};
