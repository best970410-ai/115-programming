"""使用 Streamlit 與 MediaPipe Tasks 偵測圖片中的人體姿勢。"""

from __future__ import annotations

import shutil
import tempfile
import threading
from pathlib import Path
from urllib.request import urlopen

import mediapipe as mp
import numpy as np
import streamlit as st
from mediapipe.tasks import python
from mediapipe.tasks.python import vision
from PIL import Image, ImageDraw, ImageOps, UnidentifiedImageError


MODEL_URL = (
    "https://storage.googleapis.com/mediapipe-models/pose_landmarker/"
    "pose_landmarker_lite/float16/1/pose_landmarker_lite.task"
)
MODEL_PATH = Path.home() / ".cache" / "mediapipe" / "pose_landmarker_lite.task"

# MediaPipe Pose 的 33 個關鍵點連線（索引對應 PoseLandmarker 輸出）。
POSE_CONNECTIONS = (
    (0, 1), (1, 2), (2, 3), (3, 7),
    (0, 4), (4, 5), (5, 6), (6, 8),
    (9, 10),
    (11, 12), (11, 13), (13, 15), (15, 17), (15, 19), (15, 21), (17, 19),
    (12, 14), (14, 16), (16, 18), (16, 20), (16, 22), (18, 20),
    (11, 23), (12, 24), (23, 24),
    (23, 25), (24, 26), (25, 27), (26, 28),
    (27, 29), (28, 30), (29, 31), (30, 32), (27, 31), (28, 32),
)


def ensure_model_file() -> Path:
    """將 Pose Landmarker 模型下載至使用者快取資料夾（若尚未下載）。"""
    if MODEL_PATH.is_file() and MODEL_PATH.stat().st_size > 0:
        return MODEL_PATH

    MODEL_PATH.parent.mkdir(parents=True, exist_ok=True)
    temporary_path: Path | None = None

    try:
        with urlopen(MODEL_URL, timeout=60) as response:
            with tempfile.NamedTemporaryFile(
                mode="wb", suffix=".task.tmp", dir=MODEL_PATH.parent, delete=False
            ) as temporary_file:
                temporary_path = Path(temporary_file.name)
                shutil.copyfileobj(response, temporary_file)

        if temporary_path.stat().st_size == 0:
            raise RuntimeError("下載到的模型檔案是空的。")

        temporary_path.replace(MODEL_PATH)
    finally:
        if temporary_path is not None and temporary_path.exists():
            temporary_path.unlink()

    return MODEL_PATH


@st.cache_resource(show_spinner=False)
def get_pose_landmarker() -> vision.PoseLandmarker:
    """建立並快取 MediaPipe Tasks API 的姿勢偵測器。"""
    model_path = ensure_model_file()
    options = vision.PoseLandmarkerOptions(
        base_options=python.BaseOptions(model_asset_path=str(model_path)),
        running_mode=vision.RunningMode.IMAGE,
        num_poses=1,
        min_pose_detection_confidence=0.5,
        min_pose_presence_confidence=0.5,
        min_tracking_confidence=0.5,
    )
    return vision.PoseLandmarker.create_from_options(options)


@st.cache_resource(show_spinner=False)
def get_detection_lock() -> threading.Lock:
    """偵測器為快取共用資源；鎖定以避免多個工作階段同時呼叫。"""
    return threading.Lock()


def draw_pose(image: Image.Image) -> tuple[Image.Image, bool]:
    """偵測姿勢並將骨架繪製在圖片副本上。"""
    rgb_image = image.convert("RGB")
    mp_image = mp.Image(
        image_format=mp.ImageFormat.SRGB,
        data=np.asarray(rgb_image),
    )

    with get_detection_lock():
        result = get_pose_landmarker().detect(mp_image)

    annotated_image = rgb_image.copy()
    if not result.pose_landmarks:
        return annotated_image, False

    width, height = annotated_image.size
    line_width = max(2, round(min(width, height) / 180))
    joint_radius = max(3, round(min(width, height) / 120))
    drawing = ImageDraw.Draw(annotated_image)

    for landmarks in result.pose_landmarks:
        points: list[tuple[int, int]] = []
        visible: list[bool] = []

        for landmark in landmarks:
            x = round(landmark.x * (width - 1))
            y = round(landmark.y * (height - 1))
            points.append((min(max(x, 0), width - 1), min(max(y, 0), height - 1)))

            visibility = getattr(landmark, "visibility", None)
            visible.append(visibility is None or visibility >= 0.35)

        for start, end in POSE_CONNECTIONS:
            if visible[start] and visible[end]:
                drawing.line(
                    (points[start], points[end]),
                    fill=(0, 220, 120),
                    width=line_width,
                )

        for index, (x, y) in enumerate(points):
            if visible[index]:
                drawing.ellipse(
                    (
                        x - joint_radius,
                        y - joint_radius,
                        x + joint_radius,
                        y + joint_radius,
                    ),
                    fill=(255, 75, 75),
                    outline=(255, 255, 255),
                    width=max(1, line_width // 2),
                )

    return annotated_image, True


def main() -> None:
    st.set_page_config(page_title="人體骨架偵測", page_icon="🧍", layout="wide")
    st.title("人體骨架偵測")
    st.write("載入一張圖片，MediaPipe 會偵測人體姿勢並將骨架疊加在右側圖片上。")

    uploaded_file = st.file_uploader(
        "載入圖片",
        type=["jpg", "jpeg", "png", "webp", "bmp"],
        accept_multiple_files=False,
    )

    st.divider()
    left_column, right_column = st.columns(2, gap="large")

    with left_column:
        st.subheader("原始圖片")
    with right_column:
        st.subheader("人體骨架偵測結果")

    if uploaded_file is None:
        with left_column:
            st.info("請按上方「載入圖片」選擇一張圖片。")
        with right_column:
            st.info("偵測結果會顯示在這裡。")
        return

    try:
        with Image.open(uploaded_file) as source_image:
            original_image = ImageOps.exif_transpose(source_image).convert("RGB")
    except (UnidentifiedImageError, OSError, ValueError) as error:
        st.error(f"無法讀取這張圖片，請確認檔案格式正確。詳細資訊：{error}")
        return

    with st.spinner("正在偵測人體姿勢…首次使用時也會下載 MediaPipe 模型。"):
        try:
            annotated_image, pose_found = draw_pose(original_image)
        except Exception as error:
            st.error(
                "人體骨架偵測失敗。請確認網路連線，並確認 iem_python 環境已安裝 "
                f"Streamlit 與 MediaPipe。詳細資訊：{error}"
            )
            annotated_image = original_image
            pose_found = None

    with left_column:
        st.image(original_image, caption=uploaded_file.name, use_container_width=True)
    with right_column:
        st.image(annotated_image, caption="MediaPipe PoseLandmarker", use_container_width=True)
        if pose_found is False:
            st.warning("沒有偵測到清楚的人體姿勢，右側目前顯示原圖。")


if __name__ == "__main__":
    main()
