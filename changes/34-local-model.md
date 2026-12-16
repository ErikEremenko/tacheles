- **`[local] model` now reaches the request.** The setting has been documented for as long as the
  local backend has existed, and was read by a function nothing called — so the model name sent to a
  local server was `[openai] model`, which a server particular about names would refuse while the
  config file appeared to set it. `[openai] model` is no longer used while the local backend is
  selected, and `tacheles transcribe --model X` still overrides both.
