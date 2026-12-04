Commands and Events
===================

.. _command:

Commands
--------

Commands are declared using Python decorators inside a component's class defintion. The framework scans the component's class definition at program start and registers available commands, by decoration using :code:`@command` or through the declarators in the class preamble. For instance

.. code-block::

   class MockCamera(Component):
       image_size = Parameter(type=ndarray, unit="pixels", write=False)
       exposure_time = Parameter(
           type=float, unit="mus", range=(10,1e6), kind=ParameterType.volatile(),
           verify=Verify.ack())
       data = Output({"intensity":
                      ChannelSpec(dims=("xpixel", "ypixel"), dtype='uint16',
                                  unit='counts') })

       @command
       def open_shutter(self, open: bool):
           self.driver.open_shutter()

       @command
       def acquire_data(self):
           self.driver.grab_single()

       @streaming(start=True)
       def data_start(self):
           self.driver.start_grabbing()

       @streaming(stop=True)
       def data_stop(self):
           self.driver.stop_grabbing()

       @streaming(pause=True)
       def data_pause(self):
           self.driver.pause_grabbing()


Some operations may not be allowed during continuous acquisition. Therefore, acquisition commands marked by a :code:`@streaming` decorator set the component into or release it from a busy state.

.. _event:


Events
------


.. code-block::

   class CameraAverager(Component):
       cam_data = Input(dtype='uint16', dims=2)
       averaged = Output(
           { "averaged": ChannelSpec(dims=("xpixel", "ypixel"), dtpe='float',
                                     unit='counts') }
       )
       max_std_error = Parameter(
            type=float, unit="counts", range=(0,np.nan),
            kind=ParameterType.volatile(), verify=Verify.ack()
       )
       max_samples = Parameter(
            type=int, range=(0,np.nan), kind=ParameterType.volatile(),
            verify=Verify.ack()
       )
       averaging_done = Event()
       averaging_failed = Event()

       @handler
       def take_cam_data(self, data):
           ...

       @command
       def reset_averaging(self):
           ...
