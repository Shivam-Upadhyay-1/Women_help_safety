from flask import Flask, render_template, Response
import cv2
import numpy as np
import pyttsx3

app = Flask(__name__)

# 🔊 Text to speech
engine = pyttsx3.init()
last_spoken = ""

# 📱 Use phone camera URL
cap = cv2.VideoCapture("http://10.59.249.19:8080/video")

def detect_color(frame):
    global last_spoken

    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)

    # Red
    lower_red = np.array([0,120,70])
    upper_red = np.array([10,255,255])

    # Green
    lower_green = np.array([36,100,100])
    upper_green = np.array([86,255,255])

    # Yellow
    lower_yellow = np.array([15,100,100])
    upper_yellow = np.array([35,255,255])

    red_mask = cv2.inRange(hsv, lower_red, upper_red)
    green_mask = cv2.inRange(hsv, lower_green, upper_green)
    yellow_mask = cv2.inRange(hsv, lower_yellow, upper_yellow)

    red_pixels = np.sum(red_mask)
    green_pixels = np.sum(green_mask)
    yellow_pixels = np.sum(yellow_mask)

    color = "NONE"

    if red_pixels > green_pixels and red_pixels > yellow_pixels:
        color = "STOP"
    elif green_pixels > red_pixels and green_pixels > yellow_pixels:
        color = "GO"
    elif yellow_pixels > red_pixels and yellow_pixels > green_pixels:
        color = "WAIT"

    # 🔊 Speak only if changed
    if color != last_spoken and color != "NONE":
        engine.say(color)
        engine.runAndWait()
        last_spoken = color

    return color


def generate_frames():
    while True:
        success, frame = cap.read()
        if not success:
            break

        color = detect_color(frame)

        # Display text
        cv2.putText(frame, color, (50,50),
                    cv2.FONT_HERSHEY_SIMPLEX, 1,
                    (0,255,0), 2)

        ret, buffer = cv2.imencode('.jpg', frame)
        frame = buffer.tobytes()

        yield (b'--frame\r\n'
               b'Content-Type: image/jpeg\r\n\r\n' + frame + b'\r\n')


@app.route('/')
def index():
    return render_template('templates/index.html')


@app.route('/video')
def video():
    return Response(generate_frames(),
                    mimetype='multipart/x-mixed-replace; boundary=frame')


if __name__ == "__main__":
    app.run(debug=True, port=5002)
