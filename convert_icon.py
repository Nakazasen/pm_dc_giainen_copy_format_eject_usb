from PIL import Image
import os

base_dir = os.path.dirname(os.path.abspath(__file__))
img_path = os.path.join(base_dir, "icon", "compare_soft.png")
ico_path = os.path.join(base_dir, "icon", "compare_soft.ico")

if os.path.exists(img_path):
    img = Image.open(img_path)
    # Convert to ico
    img.save(ico_path, format='ICO', sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)])
    print(f"Successfully converted to {ico_path}")
else:
    print(f"Error: {img_path} not found")
