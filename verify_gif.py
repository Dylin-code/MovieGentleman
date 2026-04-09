
import os
import sys
from PIL import Image

# Add current directory to path
sys.path.append(os.getcwd())

# Mocking some parts if needed, but let's try to use the services
try:
    from PixGentleman.backend.services.image_service import ImageService
    from PixGentleman.backend.services.hash_service import HashService
    print("Services imported successfully")
except ImportError as e:
    print(f"Import failed: {e}")
    sys.exit(1)

def test_gif_handling():
    # Find a GIF in the workspace if possible, or create a dummy one
    test_gif = "test_animation.gif"
    try:
        # Create a 2-frame GIF
        frame1 = Image.new('RGB', (100, 100), color='red')
        frame2 = Image.new('RGB', (100, 100), color='blue')
        frame1.save(test_gif, save_all=True, append_images=[frame2], duration=100, loop=0)
        print(f"Created test gif: {test_gif}")

        # Test load_image
        with ImageService.load_image(test_gif) as img:
            print(f"Loaded image mode: {img.mode}")
            print(f"Loaded image size: {img.size}")
            # Check if it's the first frame (red)
            pixel = img.getpixel((50, 50))
            if pixel == (255, 0, 0):
                print("SUCCESS: Loaded first frame (red)")
            else:
                print(f"FAILURE: Unexpected pixel color {pixel}")

        # Test phash
        phash = HashService.calculate_phash(test_gif)
        print(f"pHash: {phash}")
        if phash:
            print("SUCCESS: pHash calculated")
        else:
            print("FAILURE: pHash is None")

        # Test thumbnail
        thumb_path = "test_thumb.jpg"
        if os.path.exists(thumb_path):
            os.remove(thumb_path)
        
        if ImageService.generate_thumbnail(test_gif, thumb_path):
            print("SUCCESS: Thumbnail generated")
            with Image.open(thumb_path) as thumb:
                print(f"Thumbnail mode: {thumb.mode}")
                pixel = thumb.getpixel((10, 10))
                # Note: JPEG compression might shift colors slightly
                if pixel[0] > 200 and pixel[1] < 50 and pixel[2] < 50:
                     print("SUCCESS: Thumbnail is red-ish (first frame)")
                else:
                     print(f"FAILURE: Thumbnail color {pixel} not red-ish")
        else:
            print("FAILURE: Thumbnail generation failed")

    finally:
        if os.path.exists(test_gif):
            os.remove(test_gif)
        if os.path.exists(thumb_path):
            os.remove(thumb_path)

if __name__ == "__main__":
    test_gif_handling()
