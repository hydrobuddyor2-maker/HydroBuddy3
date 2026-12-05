"""Physical advisory calculations, independent of crop targets and actuators."""
from .climate import _svp

def moisture_advice(reading, physics, target):
    inside = _svp(reading.air_temp_c)*reading.rh_percent/100
    outside = None
    if reading.outside_temp_c is not None and reading.outside_rh_percent is not None and reading.outside_temp_c >= -40:
        outside = _svp(reading.outside_temp_c)*reading.outside_rh_percent/100
    delta = None if outside is None else inside-outside
    notes=[]
    if physics["leaf_condensation_possible"] is True:
        notes.append({"code":"condensation","priority":"high","message_fa":"خطر میعان روی برگ وجود دارد؛ دمای برگ و گردش هوا بررسی شود."})
    elif physics["leaf_temp_measured"] is False:
        notes.append({"code":"leaf_missing","priority":"information","message_fa":"برای بررسی میعان برگ، دمای سطح برگ را اندازه‌گیری کنید."})
    if delta is None:
        notes.append({"code":"outside_missing","priority":"information","message_fa":"مقایسه رطوبت به دما و رطوبت معتبر بیرون نیاز دارد."})
    elif delta > 1e-9:
        notes.append({"code":"drying_gradient","priority":"review","message_fa":"هوای بیرون بخار آب کمتری دارد؛ امکان رطوبت‌زدایی با تهویه را با توجه به دما، باد و انرژی بررسی کنید."})
    elif delta < -1e-9:
        notes.append({"code":"moistening_gradient","priority":"review","message_fa":"هوای بیرون بخار آب بیشتری دارد؛ تهویه به تنهایی راهکار رطوبت‌زدایی نیست."})
    else:
        notes.append({"code":"no_gradient","priority":"information","message_fa":"اختلاف فشار بخار داخل و بیرون مشاهده نشد."})
    if target is not None:
        v=physics["leaf_vpd_kpa"]
        status="below_target" if v<target[0] else "above_target" if v>target[1] else "within_target"
        msg={"below_target":"VPD برگ کمتر از هدف واردشده است.","above_target":"VPD برگ بیشتر از هدف واردشده است.","within_target":"VPD برگ در محدوده هدف واردشده است."}
        notes.append({"code":status,"priority":"review","message_fa":msg[status],"reference":reading.leaf_vpd_target_reference})
    return {"inside_vapor_pressure_kpa":inside,"outside_vapor_pressure_kpa":outside,
            "inside_minus_outside_kpa":delta,"assumption":"equal total pressure; not a ventilation flow or energy prediction",
            "advice":notes,"physics_reference":physics["physics_reference"],
            "field_use_approved":False,"automatic_actuator_commands":[]}
