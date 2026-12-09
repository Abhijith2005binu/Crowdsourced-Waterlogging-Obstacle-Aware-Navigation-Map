"""Export calibrated PyTorch model to ONNX (BUILD_PROMPT.md Section 5 Part A)."""

import argparse
import torch

from train import build_model
from calibrate import TemperatureScaling


def export(model_path: str, model_name: str, num_classes: int,
           calibrated: bool, out_path: str, device: str = "cpu"):
    base = build_model(model_name, num_classes, pretrained=False).to(device)
    if calibrated:
        model = TemperatureScaling(base).to(device)
        model.load_state_dict(torch.load(model_path, map_location=device))
    else:
        base.load_state_dict(torch.load(model_path, map_location=device))
        model = base
    model.eval()

    dummy = torch.randn(1, 3, 224, 224).to(device)
    torch.onnx.export(
        model,
        dummy,
        out_path,
        export_params=True,
        opset_version=13,
        do_constant_folding=True,
        input_names=["input"],
        output_names=["output"],
        dynamic_axes={"input": {0: "batch"}, "output": {0: "batch"}},
    )
    print(f"Exported ONNX model to {out_path}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--model-path", required=True)
    parser.add_argument("--model", default="mobilenetv2", choices=["mobilenetv2", "efficientnet_b0"])
    parser.add_argument("--num-classes", type=int, default=6)
    parser.add_argument("--calibrated", action="store_true")
    parser.add_argument("--out-path", default="model.onnx")
    args = parser.parse_args()
    export(args.model_path, args.model, args.num_classes, args.calibrated, args.out_path)
