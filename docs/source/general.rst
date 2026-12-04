General Design Rules
====================

* The framework should have a modular structure.
* Graphics and functionality should remain separated as much as possible.
* All units should be designed in a spirit of extensibility to be able to incorporate future needs, i.e. devices/recipes where details remain to be specified as well as entirely new entities.
* The framework should have as few dependencies as possible beyond Python's built-in features.
* Graphics uses pyqtgraph. Storage uses nexus. Units derived from the :code:`Component` class may depend on various libraries according to their need.
* All code has to be well documented in a fashion that it can be automatically handled by the sphinx documentation system.


Overall Structure
=================

The framework shall consist of units which are interacting on three different levels: data, command/response and events.


Data Layer
----------

The data layer is organized as producer-consumer model.

* Acquisition devices are typical producers.
* Graphical display and storage are typical consumers.
* Data processing units like an averager or an outlier remover are both producer and consumer.

These units share a common base class :code:`Component`. Specific device drivers, data processors, display units and storage handlers are derived from this class and declare their capabilties to the framework in their class preamble (c.f. :ref:`component`).

Data is transported by the framework. Components emit data whithout caring who may receive them. Consumers receive data without knowledge where they come from. The framework takes care of accounting, buffering and copying as needed (c.f. :ref:`stream`).

Each component runs in its own thread and is owned by its own runtime object which controls the component's thread. Data is sent over thread boundaries such that the receiveing methods are always running in the thread of the consumer. The producer may or may not block until the receiver(s) has/have accepted the data, depending on the policy of the connection. In case of an input buffer overflow, the policy of the connection defines the reaction, drop newest, drop oldest, stop and emit failure etc.


Command-Response Layer
----------------------

Commands are typically issued by a central engine. That may be a dashboard, a sequencer or another controlling unit. They advice components to perform tasks. Components send their status in return and, if needed, events like telling that some target was reached. Thinking in terms of a state-machine running in the engine, commands are typically issued after a new state has been entered. Returning status reports (and events) are typically used to initiate a transition to the next state. Commands are always executed in the thread of the component. Commands and responses are transmitted over thread boundaries using queues. This ensures serialized access to devices controlled by components.


Event Layer
-----------

Events are asynchronous notification messages sent by components whenever signalling the change of its state or some internal parameter may be appropriate. The same type of cross-thread mechanim as with commands is used. Examples are

* An averaging unit has reached the predefined limit of statistcal convergence.
* A component has lost the connection to its device.
* The user has clicked the pause button.
* A camera tells that the background level has drifted and needs to be remeasured.
