"""Optional one-to-one webcam comparison, not a standalone authenticator.
Images are processed in memory; only an encrypted enrollment vector is retained.
The randomized movement task is NOT certified presentation-attack detection.
"""
import base64
import io
import os
import secrets
import threading
from pathlib import Path

MODELS = Path(__file__).resolve().parent / "models"
DETECT = MODELS / "face_detection_yunet_2023mar.onnx"
MATCH = MODELS / "face_recognition_sface_2021dec_int8.onnx"
LOCK = threading.Lock()
ENGINE = None
THRESHOLD = 0.50  # conservative provisional cosine threshold; validate locally


class FaceError(ValueError):
    pass


def cipher():
    from cryptography.fernet import Fernet
    return Fernet(os.environ["FACE_TEMPLATE_KEY"].encode("ascii"))


def enabled():
    if os.getenv("FACE_WEBCAM_ENABLED", "").lower() not in ("1", "true", "yes"):
        return False
    try:
        import cv2
        import numpy
        from PIL import Image
        cipher()
        return DETECT.stat().st_size > 100000 and MATCH.stat().st_size > 1000000
    except (ImportError, OSError, ValueError, KeyError, AttributeError):
        return False


def task():
    sides = ["left", "right"]
    if secrets.randbelow(2):
        sides.reverse()
    return ["center"] + sides


def models():
    global ENGINE
    import cv2
    if ENGINE is None:
        cv2.setNumThreads(1)
        ENGINE = (cv2.FaceDetectorYN.create(str(DETECT), "", (640,480), 0.85, 0.3, 100),
                  cv2.FaceRecognizerSF.create(str(MATCH), ""))
    return ENGINE


def decode_image(data):
    from PIL import Image, UnidentifiedImageError
    import numpy as np
    import cv2
    if not isinstance(data, str) or len(data) > 240000:
        raise FaceError("Camera frame too large or invalid.")
    try:
        raw = base64.b64decode(data, validate=True)
        with Image.open(io.BytesIO(raw)) as im:
            if im.format != "JPEG" or not 240 <= im.width <= 640 or not 180 <= im.height <= 480:
                raise FaceError("Invalid camera frame dimensions.")
            im.load()
            return cv2.cvtColor(np.asarray(im.convert("RGB")), cv2.COLOR_RGB2BGR)
    except (ValueError, OSError, UnidentifiedImageError) as exc:
        raise FaceError("Could not read the camera frame.") from exc


def feature(image, direction):
    import numpy as np
    import cv2
    height, width = image.shape[:2]
    detector, recognizer = models()
    detector.setInputSize((width, height))
    _, faces = detector.detect(image)
    if faces is None or len(faces) != 1:
        raise FaceError("Exactly one clearly visible face is required in every frame.")
    face = faces[0]
    x,y,w,h = map(float, face[:4])
    if w < width * 0.18 or w > width * 0.65 or h < height * 0.25 or x < 0 or y < 0 or x+w > width or y+h > height:
        raise FaceError("Keep your whole face visible and at a comfortable distance.")
    center = (x + w/2) / width
    limits = {"center":(0.39,0.61), "left":(0.12,0.40), "right":(0.60,0.88)}
    low, high = limits[direction]
    if not low <= center <= high:
        raise FaceError("Face position did not match the movement instruction. Try again.")
    crop = image[int(y):max(int(y)+1,int(y+h)),int(x):max(int(x)+1,int(x+w))]
    if crop.size == 0 or float(cv2.Laplacian(cv2.cvtColor(crop,cv2.COLOR_BGR2GRAY),cv2.CV_64F).var()) < 22:
        raise FaceError("Image is too blurry. Use good lighting and hold still.")
    vector = recognizer.feature(recognizer.alignCrop(image, face)).reshape(-1).astype(np.float32)
    norm = np.linalg.norm(vector)
    if vector.size != 128 or not np.isfinite(vector).all() or norm < 1e-6:
        raise FaceError("Face could not be processed.")
    return vector/norm


def vectors(frames, directions):
    import numpy as np
    if not isinstance(frames,list) or len(frames)!=3 or len(directions)!=3 or len(set(directions))!=3:
        raise FaceError("Three camera captures are required.")
    if not all(isinstance(x,str) for x in frames) or len(set(frames))!=3:
        raise FaceError("Repeated or malformed camera captures.")
    with LOCK:
        values = [feature(decode_image(f), d) for f,d in zip(frames,directions)]
    if min(float(np.dot(a,b)) for i,a in enumerate(values) for b in values[i+1:]) < THRESHOLD:
        raise FaceError("The same face must be visible throughout the movement check.")
    return values


def enroll(frames,directions):
    import numpy as np
    value=np.mean(vectors(frames,directions),axis=0)
    value=(value/np.linalg.norm(value)).astype("<f4")
    return cipher().encrypt(value.tobytes()).decode("ascii")


def verify(frames,directions,token):
    import numpy as np
    value=np.frombuffer(cipher().decrypt(token.encode("ascii")),dtype="<f4")
    if value.size!=128 or not np.isfinite(value).all():
        raise FaceError("Face template is invalid. Register again.")
    return all(float(np.dot(x,value))>=THRESHOLD for x in vectors(frames,directions))
