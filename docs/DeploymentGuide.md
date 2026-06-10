# Raspberry Pi Zero 2W based Voting System using Facial Recognition - Deployment & Installation Guide

This document outlines hardware assembly, Raspberry Pi OS configuration, dependency installation, and server startup procedures for the voting system.

---

## 1. Hardware Assembly & GPIO Wiring

### Components Required
1. Raspberry Pi Zero 2W (or Raspberry Pi 3/4/5)
2. Raspberry Pi Camera Module v1.3 (connected via flat CSI ribbon cable)
3. 3x Momentary Push Buttons (normally open)
4. Jumper wires & breadboard/soldering kit
5. 5V 2.5A Micro-USB power supply

### GPIO Button Wiring Pinout

All three buttons are configured with **internal pull-up resistors**. They must be wired from their respective GPIO pins to **GND** (Ground). When pressed, the circuit completes, pulling the signal to Low (active-low state).

```
   Raspberry Pi Zero 2W Header (Top View)
   +---------------------------------------+
   |  (3.3V) (5V)   (5V)   (GND)  (GPIO14) |
   |  [ Pin 1 - 9 ]                        |
   |  (GPIO17) (GPIO27) (GND)  (GPIO22)    |
   |     |        |      |        |        |
   +-----|--------|------|--------|--------+
         |        |      |        |
       +---+    +---+    |      +---+
       | A |    | B |    |      | C |  (Push Buttons)
       +---+    +---+    |      +---+
         |        |      |        |
         +--------+------+--------+
                         |
                       (GND)
```

| Physical Button | Function | BCM Pin (GPIO) | Physical Pin | Ground Connection |
|:---|:---|:---|:---|:---|
| Button 1 | Candidate A (Alice Smith) | GPIO 17 | Pin 11 | Pin 9 / 14 / 20 / 25 / 30 / 34 / 39 |
| Button 2 | Candidate B (Bob Jones) | GPIO 27 | Pin 13 | Pin 9 / 14 / 20 / 25 / 30 / 34 / 39 |
| Button 3 | Candidate C (Charlie Brown) | GPIO 22 | Pin 15 | Pin 9 / 14 / 20 / 25 / 30 / 34 / 39 |

---

## 2. Raspberry Pi OS Installation

For optimum performance on the Pi Zero 2W (512MB RAM), we recommend **Raspberry Pi OS Lite (64-bit)** (Bookworm or Bullseye).

1. Flash the OS to a micro-SD card (minimum 8GB) using **Raspberry Pi Imager**.
2. Configure username/password and Wi-Fi/SSH access in the Imager settings.
3. Power on the Pi and log in via SSH.

### Enable Camera Interface
Run the Raspberry Pi Configuration tool:
```bash
sudo raspi-config
```
Navigate to: **Interface Options $\rightarrow$ Camera $\rightarrow$ Enable**.
Restart the Raspberry Pi:
```bash
sudo reboot
```

---

## 3. Software Installation & Dependencies

Update system packages and install compiler tools and OpenCV system libraries (necessary for OpenCV on Lite OS versions):

```bash
sudo apt update
sudo apt upgrade -y
sudo apt install -y python3-pip python3-dev build-essential libatlas-base-dev libopenjp2-7 libtiff6 libjpeg-dev libpng-dev libavcodec-dev libavformat-dev libswscale-dev libv4l-dev libxvidcore-dev libx264-dev libgtk-3-dev
```

### Clone Project & Setup Python Environment
Navigate to your desired directory and set up the repository:

```bash
cd ~
git clone https://github.com/[username]/Facial-recognition-based-voting-system.git facial-voting-system
cd facial-voting-system
```

Create a Virtual Environment:
```bash
python3 -m venv venv
source venv/bin/activate
```

Install Dependencies:
```bash
pip install -r requirements.txt
```

---

## 4. Initializing Models & Launching the Application

### 4.1 Download Facial Detection Model
Run the installer utility to download the YuNet model file:
```bash
python install_models.py
```
*Verify that `data/models/face_detection_yunet_2023mar.onnx` exists.*

### 4.2 Start App Server
Run the Flask application:
```bash
python app.py
```

Open a web browser on a device on the same local network:
- **Voter Interface**: `http://<pi-ip-address>:5000/`
- **Admin Dashboard**: `http://<pi-ip-address>:5000/admin` (Username: `admin`, Password: `securepass`)

---

## 5. Auto-Start on System Boot (Systemd Setup)

To configure the voting system to launch automatically when the Raspberry Pi boots:

1. Create a service file:
   ```bash
   sudo nano /etc/systemd/system/facial-voting.service
   ```
2. Paste the following configuration:
   ```ini
   [Unit]
   Description=Raspberry Pi Zero 2W based Voting System using Facial Recognition
   After=network.target

   [Service]
   Type=simple
   User=pi
   WorkingDirectory=/home/pi/facial-voting-system
   ExecStart=/home/pi/facial-voting-system/venv/bin/python app.py
   Restart=always
   RestartSec=5

   [Install]
   WantedBy=multi-user.target
   ```
3. Enable and start the service:
   ```bash
   sudo systemctl daemon-reload
   ```
   ```bash
   sudo systemctl enable facial-voting.service
   ```
   ```bash
   sudo systemctl start facial-voting.service
   ```
