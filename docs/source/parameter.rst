.. _parameter:

Parameters
==========

A parameter is a numerical value or a string used to controll some function of a component. It is declared in the preample of a component's class definition using a Python declarator. Parameters can either be stored in persistent memory on a physical device (mode "persistent") or they may have to be set at each initialization of a component (mode "volatile"). A special type of parameter is the set value of an actuator (mode "actuator"). An actuator value may take much more to settle.

Typical parameter declarations may look like

.. code-block::

   class SomeSpectrometer(Component):

       integration_time = Parameter(
           type=float, unit="mus", range=(10,1e6), kind=ParameterType.volatile(),
           verify=Verify.ack()
       )
       wavelength = Parameter(
           type=float, unit="nm", range=(300,900),
           kind=ParameterType.actuator(),
           verify=Verify.hw_event(tolerance=0.1),
       )
       slit = Parameter(
           type=float, unit="m", range=(1,1e-3),
           kind=ParameterType.persistent(),
           verify=Verify.read_back(tolerance=1e-3)
       )

By using a declarator, the base class :code:`Component` can implement the general machinery for accepting and verifying a parameter change and for performing the necessary actions on the hardware. In this example, the spectrometer's component would accept commands like :code:`set_integration_time` and :code:`get_integration_time` and would emit events like :code:`target_reached` or a :code:`timed_out`.

Issuing a command for reading or writing a parameter will return a status event and the current value. Setting a parameter involves also checking before that the given value is within the allowed limits, if there are such, and afterwards applying the verification method described in the parameter's definition.
