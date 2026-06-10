import os
import urllib.request
import logging

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

YUNET_URL = "https://raw.githubusercontent.com/opencv/opencv_zoo/master/models/face_detection_yunet/face_detection_yunet_2023mar.onnx"
OUTPUT_DIR = "data/models"
OUTPUT_FILE = os.path.join(OUTPUT_DIR, "face_detection_yunet_2023mar.onnx")

def download_progress(count, block_size, total_size):
    """Callback function to display download progress in the terminal."""
    percent = int(count * block_size * 100 / total_size)
    percent = min(100, percent)
    sys.stdout.write(f"\rDownloading YuNet Model: {percent}% completed")
    sys.stdout.flush()

if __name__ == "__main__":
    import sys
    print("="*60)
    print("Raspberry Pi Zero 2W Voting System - Model Installer")
    print("="*60)

    logger.info("Preparing destination directory: %s", OUTPUT_DIR)
    os.makedirs(OUTPUT_DIR, exist_ok=True)

    if os.path.exists(OUTPUT_FILE):
        logger.info("YuNet Model already exists at %s. No download needed.", OUTPUT_FILE)
        sys.exit(0)

    logger.info("Downloading YuNet model ONNX file from: %s", YUNET_URL)
    try:
        urllib.request.urlretrieve(YUNET_URL, OUTPUT_FILE, download_progress)
        print("\n")
        logger.info("YuNet model downloaded successfully and saved to %s", OUTPUT_FILE)
    except Exception as e:
        print("\n")
        logger.error("Failed to download model file: %s", e)
        logger.warning(
            "Offline Fallback: The voting app will automatically use the standard Haar Cascade "
            "face detector if this file is missing. You can also manually download the model file "
            "from GitHub and place it in 'data/models/face_detection_yunet_2023mar.onnx' later."
        )
        sys.exit(1)
