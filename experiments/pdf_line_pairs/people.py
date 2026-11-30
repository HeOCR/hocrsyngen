"""A local face and person check that runs on a capture before anything else looks at it. Any hit drops the capture.

The default uses only detectors that ship inside OpenCV (Haar cascades for faces, the HOG pedestrian detector). They
are weak: they miss turned, small and partly hidden people, and can fire on page content. A stronger local detector
can be passed in as any callable `image_bgr -> list of hit names`.
"""
from __future__ import annotations

import cv2

WORK_EDGE = 1600
CASCADES = ("haarcascade_frontalface_default.xml", "haarcascade_profileface.xml")


class OpenCvPeople:
    name = "opencv-haar-faces+hog-person"

    def __init__(self):
        self.faces = [cv2.CascadeClassifier(cv2.data.haarcascades + n) for n in CASCADES]
        if any(c.empty() for c in self.faces):
            raise ValueError("OpenCV's face cascades are missing")
        self.people = cv2.HOGDescriptor()
        self.people.setSVMDetector(cv2.HOGDescriptor_getDefaultPeopleDetector())

    def __call__(self, image) -> list[str]:
        scale = min(1.0, WORK_EDGE / max(image.shape[:2]))
        small = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        gray = cv2.equalizeHist(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY))
        hits = []
        size = max(48, min(gray.shape) // 14)
        for view in (gray, cv2.flip(gray, 1)):
            for cascade in self.faces:
                if len(cascade.detectMultiScale(view, 1.1, 7, minSize=(size, size))):
                    hits.append("face")
        _, weights = self.people.detectMultiScale(small, winStride=(8, 8), padding=(8, 8), scale=1.05)
        if any(float(w) > 1.0 for w in getattr(weights, "ravel", lambda: [])()):
            hits.append("person")
        return sorted(set(hits))
