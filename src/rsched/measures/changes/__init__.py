"""Did a change to a routine help? Changes are found from the runs themselves (`keys`), judged
on per-run signals (`signals`, `effects`), across the fleet (`fleet`, `timeline`), by whether the
failure they met came back (`moment`), against what their proposer promised (`contracts`,
over the rows `contract_record` writes), and per model (`model_fit`). All of it is read off the
usage stream; `contract_record` is the one writer.
"""
